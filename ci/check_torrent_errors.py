#!/usr/bin/env python3
"""Usage: check_torrent_errors.py QBITTORRENT_NOX before|after|nocheck LIBTORRENT_VERSION"""

import hashlib
import json
import os
import pathlib
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid

PIECE = 64 * 1024
BLOCK = 16 * 1024


def bencode(v):
    if isinstance(v, int):
        return b"i%de" % v
    if isinstance(v, str):
        v = v.encode()
    if isinstance(v, bytes):
        return b"%d:%s" % (len(v), v)
    items = sorted((k.encode() if isinstance(k, str) else k, x) for k, x in v.items())
    return b"d" + b"".join(bencode(k) + bencode(x) for k, x in items) + b"e"


def merkle(nodes):
    while len(nodes) > 1:
        nodes = [hashlib.sha256(nodes[i] + nodes[i + 1]).digest() for i in range(0, len(nodes), 2)]
    return nodes[0]


def make_torrent(folder, name, pieces, hybrid=False, broken=(), ssl_cert=None):
    """`pieces` must be a power of two, so that no Merkle padding is needed"""
    data = os.urandom(pieces * PIECE)
    (folder / name).write_bytes(data)
    chunks = [data[i:i + PIECE] for i in range(0, len(data), PIECE)]
    v1 = [bytearray(hashlib.sha1(c).digest()) for c in chunks]
    for i in broken:
        v1[i][0] ^= 0xFF
    info = {"name": name, "piece length": PIECE, "length": len(data), "pieces": b"".join(v1)}
    if ssl_cert:
        info["ssl-cert"] = ssl_cert
    torrent = {"info": info}
    if hybrid:
        layer = [merkle([hashlib.sha256(c[j:j + BLOCK]).digest() for j in range(0, PIECE, BLOCK)]) for c in chunks]
        root = merkle(layer)
        info["meta version"] = 2
        info["file tree"] = {name: {"": {"length": len(data), "pieces root": root}}}
        torrent["piece layers"] = {root: b"".join(layer)}
    return bencode(torrent)


def recv_exact(conn, size):
    buf = b""
    while len(buf) < size:
        part = conn.recv(size - len(buf))
        if not part:
            raise ConnectionError("closed")
        buf += part
    return buf


def serve_metadata(server, metadata):
    """A peer which sends metadata that matches the info hash but is not a valid info dictionary"""
    info_hash = hashlib.sha1(metadata).digest()

    def extended(conn, ext_id, payload):
        conn.sendall(struct.pack(">IBB", len(payload) + 2, 20, ext_id) + payload)

    while True:
        conn, _ = server.accept()
        try:
            conn.settimeout(20)
            recv_exact(conn, 68)
            conn.sendall(b"\x13BitTorrent protocol" + b"\0\0\0\0\0\x10\0\0" + info_hash + b"-XX0001-" + os.urandom(12))
            extended(conn, 0, bencode({"m": {"ut_metadata": 1}, "metadata_size": len(metadata)}))
            their_id = None
            while True:
                size, = struct.unpack(">I", recv_exact(conn, 4))
                msg = recv_exact(conn, size)
                if msg[:1] != b"\x14":
                    continue
                if msg[1] == 0:
                    tail = msg.split(b"11:ut_metadatai", 1)[1]
                    their_id = int(tail[:tail.index(b"e")])
                elif b"8:msg_typei0e" in msg:
                    extended(conn, their_id, bencode({"msg_type": 1, "piece": 0, "total_size": len(metadata)}) + metadata)
        except (OSError, IndexError) as e:
            print(f"peer connection ended: {e!r}")
        finally:
            conn.close()


class Client:
    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}/api/v2/"

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.read()

    def post(self, path, **fields):
        with urllib.request.urlopen(self.base + path, urllib.parse.urlencode(fields).encode(), timeout=10) as r:
            return r.read()

    def add(self, content, save_path):
        boundary = uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="savepath"\r\n\r\n{save_path}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="torrents"; filename="t.torrent"\r\n'
                f"Content-Type: application/x-bittorrent\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
        request = urllib.request.Request(self.base + "torrents/add", body
                                         , {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(request, timeout=10) as r:
            return r.read()

    def torrent(self, name):
        return next((t for t in json.loads(self.get("torrents/info")) if t["name"] == name), None)

    def log(self):
        return [m["message"] for m in json.loads(self.get("log/main"))]


def wait_for(what, condition, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if condition():
                return
        except OSError:
            pass
        time.sleep(0.2)
    raise TimeoutError(what)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    binary, mode, version = sys.argv[1:]
    has_v2 = not version.startswith("1.")
    fixed = (mode != "before")
    # name: (expected "Torrent errored" lines, expected "File error alert" lines); None: only report
    expected = {"valid.bin": (0, 0), "file.bin": (1 if mode == "nocheck" else 0, 1)
                , "ssl.bin": (1, 0), "metadata.bin": (int(fixed), 0)}
    if has_v2:
        expected["hybrid.bin"] = (int(fixed), 0)
        expected["many.bin"] = (None if fixed else 0, 0)

    root = pathlib.Path(tempfile.mkdtemp())
    data = root / "data"
    data.mkdir()
    config = root / "profile/qBittorrent/config"
    config.mkdir(parents=True)
    (config / "qBittorrent.conf").write_text(
        "[LegalNotice]\nAccepted=true\n\n[Preferences]\nWebUI\\LocalHostAuth=false\n\n[BitTorrent]\n"
        "Session\\DHTEnabled=false\nSession\\LSDEnabled=false\nSession\\PeXEnabled=false\n"
        "Session\\Encryption=2\nSession\\BTProtocol=TCP\n")

    bad_metadata = bencode({"name": "metadata.bin"})
    server = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=serve_metadata, args=(server, bad_metadata), daemon=True).start()

    port = free_port()
    process = subprocess.Popen([binary, f"--profile={root / 'profile'}", f"--webui-port={port}"]
                               , stdin=subprocess.DEVNULL)
    client = Client(port)
    lines = []
    try:
        wait_for("WebAPI", lambda: client.get("app/version"))

        client.add(make_torrent(data, "valid.bin", 16), data)
        client.add(make_torrent(data, "file.bin", 16), data)
        client.add(make_torrent(data, "ssl.bin", 16, ssl_cert="not a certificate"), data)
        magnet_hash = hashlib.sha1(bad_metadata).hexdigest()
        client.post("torrents/add", urls=f"magnet:?xt=urn:btih:{magnet_hash}&dn=metadata.bin", savepath=str(data))
        if has_v2:
            client.add(make_torrent(data, "hybrid.bin", 16, hybrid=True, broken=[5]), data)
            client.add(make_torrent(data, "many.bin", 256, hybrid=True, broken=range(256)), data)

        def is_complete(name):
            t = client.torrent(name)
            return t and t["progress"] == 1 and not t["state"].startswith("checking")

        def is_errored(name):
            t = client.torrent(name)
            return t and t["state"] == "error"

        wait_for("valid.bin complete", lambda: is_complete("valid.bin"))
        wait_for("file.bin complete", lambda: is_complete("file.bin"))

        (data / "file.bin").chmod(0)
        assert not os.access(data / "file.bin", os.R_OK), "must not run as root"
        client.post("torrents/recheck", hashes=client.torrent("file.bin")["hash"])

        wait_for("metadata.bin known", lambda: client.torrent("metadata.bin"))
        client.post("torrents/addPeers", hashes=magnet_hash, peers=f"127.0.0.1:{server.getsockname()[1]}")
        for name in expected:
            if name != "valid.bin":
                wait_for(f"{name} errored", lambda name=name: is_errored(name))
        time.sleep(3)  # longer than the time the session remembers a file error
        for name in expected:
            print(f"status: {name}: {client.torrent(name)['state']}: {client.torrent(name).get('error')}")
    finally:
        try:
            lines = client.log()
        finally:
            process.terminate()
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                process.kill()
        print("\n".join(f"log: {line}" for line in lines))

    ok = True
    for name, wanted in expected.items():
        got = tuple(sum(line.startswith(prefix) and f'Torrent: "{name}"' in line for line in lines)
                    for prefix in ("Torrent errored.", "File error alert."))
        good = all(w is None or w == g for w, g in zip(wanted, got))
        if name == "many.bin" and fixed:
            good = good and got[0] >= 1
        ok = ok and good
        print(f"RESULT {version} {mode} {name}: torrent={got[0]} file={got[1]} expected={wanted} {'OK' if good else 'FAIL'}")
    sys.exit(not ok)


if __name__ == "__main__":
    main()
