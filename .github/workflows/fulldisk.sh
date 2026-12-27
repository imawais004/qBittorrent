#!/bin/bash
# Temporary: simulate a full disk. Usage: fulldisk.sh <qbittorrent-nox>
QBT="$1"
get() { curl -sf -m 5 "http://127.0.0.1:$1/api/v2/app/preferences" | python3 -c 'import json,sys; print(json.load(sys.stdin)["web_ui_session_timeout"])' 2>/dev/null || echo unavailable; }
put() { curl -sf -m 5 --data-urlencode "json={\"web_ui_session_timeout\":$2}" "http://127.0.0.1:$1/api/v2/app/setPreferences" || echo "[$1] set failed"; }
start() { "$QBT" --confirm-legal-notice --profile="$P" --webui-port="$1" >>"/tmp/out-$1.log" 2>&1 & PID=$!
  for _ in $(seq 40); do curl -s -o /dev/null -m 2 "http://127.0.0.1:$1/" && return; sleep 0.5; done; echo "[$1] did not start"; }
scenario() {
  local port="$2"; P="/mnt/qbt-$1"; C="$P/qBittorrent/config"
  sudo mkdir -p "$P"; sudo mount -t tmpfs -o size=32m,mode=1777 tmpfs "$P"; mkdir -p "$C"
  printf '[Preferences]\nWebUI\\LocalHostAuth=false\n' > "$C/qBittorrent.conf"
  start "$port"; put "$port" 4321; sleep 8
  grep -q 'SessionTimeout=4321' "$C/qBittorrent.conf" || { echo "$1: SETUP FAILED"; ls -la "$C"; return 2; }
  [ "$1" = onlynew ] && mv "$C/qBittorrent.conf" "$C/qBittorrent_new.conf"
  cat /dev/zero > "$P/fill" 2>/dev/null; df "$P" | tail -1
  put "$port" 1234; sleep 8
  echo "[$1] save errors logged: $(curl -sf -m 5 "http://127.0.0.1:$port/api/v2/log/main" | grep -o 'error occurred while trying to write the configuration' | wc -l)"
  kill -TERM "$PID"; wait "$PID"
  echo "[$1] files after exit:"; ls -la "$C"
  rm "$P/fill"; start "$port"; local v; v="$(get "$port")"
  kill -TERM "$PID"; wait "$PID"
  if [ "$v" = 4321 ]; then echo "RESULT $1: SURVIVED ($v)"; else echo "RESULT $1: LOST ($v)"; return 1; fi
}
scenario plain 18081 > /tmp/plain.txt 2>&1 & A=$!
scenario onlynew 18082 > /tmp/onlynew.txt 2>&1 & B=$!
wait $A; a=$?; wait $B; b=$?
cat /tmp/plain.txt /tmp/onlynew.txt
exit $((a + b))
