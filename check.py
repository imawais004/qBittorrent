import base64, hashlib, json, os, secrets, string, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
build = sys.argv[1]
key = 'qbt_' + ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(28))
wrong = 'qbt_' + 'x' * 28
salt = os.urandom(16)
pbkdf2 = base64.b64encode(salt).decode() + ':' + base64.b64encode(hashlib.pbkdf2_hmac('sha512', secrets.token_bytes(12), salt, 100000)).decode()
failed = 0
def check(name, got, want):
    global failed
    failed += got != want
    print('PASS' if got == want else 'FAIL', f'{name}: {got}' + ('' if got == want else f' (expected {want})'))
def start(name, port, api_key):
    conf = f'{os.getcwd()}/{name}/qBittorrent/config'; os.makedirs(conf)
    with open(conf + '/qBittorrent.conf', 'w') as f:
        f.write(f'''[LegalNotice]
Accepted=true

[BitTorrent]
Session\\InterfaceAddress=127.0.0.1
Session\\DHTEnabled=false
Session\\LSDEnabled=false

[Preferences]
WebUI\\Enabled=true
WebUI\\Address=127.0.0.1
WebUI\\Port={port}
WebUI\\LocalHostAuth=true
WebUI\\Username=test
WebUI\\Password_PBKDF2="@ByteArray({pbkdf2})"
''' + (f'WebUI\\APIKey={api_key}\n' if api_key else ''))
    return subprocess.Popen(['squashfs-root/AppRun', f'--profile={os.getcwd()}/{name}'], stdout=open(name + '.log', 'w'), stderr=subprocess.STDOUT)
def req(port, path, headers={}, prefs=None):
    data = urllib.parse.urlencode({'json': json.dumps(prefs)}).encode() if prefs else None
    try:
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{port}/api/v2/{path}', headers=headers, data=data), timeout=5) as r:
            return r.status, r.read().decode(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, '', e.headers
def wait(port):
    for _ in range(60):
        try: return req(port, 'app/version')
        except OSError: time.sleep(.5)
    for n in ('keyed', 'nokey'): print(n, 'log:', open(n + '.log').read()[-3000:])
    raise SystemExit(f'port {port} never came up')
bearer = lambda k: {'Authorization': 'Bearer ' + k}
xkey = lambda k: {'X-API-Key': k}
procs = [start('keyed', 18080, key), start('nokey', 18081, None)]
try:
    wait(18080); wait(18081)
    api = req(18080, 'app/webapiVersion', bearer(key))[1]
    print('qBittorrent', req(18080, 'app/version', bearer(key))[1], '| WebAPI', api)
    v = (tuple(map(int, api.split('.'))) + (0, 0))[:3]  # 2.17.0 is reported as 2.17
    since216, since217 = v >= (2, 16, 0), v >= (2, 17, 0)
    check('expected API generation', (since216, since217), {'5.2.4': (False, False), '5.3.2': (True, False), 'master': (True, True)}[build])
    prefs = lambda: json.loads(req(18080, 'app/preferences', bearer(key))[1])
    setp = lambda p: req(18080, 'app/setPreferences', bearer(key), p)[0] in (200, 204)
    passwords = ['dyndns_password', 'mail_notification_password', 'proxy_password']
    check('setting dummy passwords accepted', setp({k: 'dummy-value' for k in passwords}), True)
    p = prefs()
    for k in ('export_dir', 'export_dir_fin', 'mail_notification_ssl_enabled'): check(f'{k} listed', k in p, not since216)
    types = {'torrent_files_backup_enabled': bool, 'torrent_files_backup_dir': str, 'torrent_files_finished_backup_dir_enabled': bool, 'torrent_files_finished_backup_dir': str, 'remove_torrent_file_backup': bool, 'mail_notification_encryption_type': str}
    for k, t in types.items(): check(f'{k} type', type(p.get(k)).__name__, t.__name__ if since216 else 'NoneType')
    for k in passwords: check(f'{k} listed', k in p, not since217)
    if since216:
        for e in ('None', 'STARTTLS', 'SMTPS'):
            setp({'mail_notification_encryption_type': e}); check('encryption type round trip', prefs()['mail_notification_encryption_type'], e)
        want = {'torrent_files_backup_enabled': True, 'torrent_files_backup_dir': '/tmp/a', 'torrent_files_finished_backup_dir_enabled': True, 'torrent_files_finished_backup_dir': '/tmp/b', 'remove_torrent_file_backup': True}
        setp(want); p = prefs(); check('backup settings round trip', {k: p[k] for k in want}, want)
    rejected = 401 if since217 else 403
    for name, port, h, want in (
        ('valid Bearer key', 18080, bearer(key), 200),
        ('invalid Bearer key', 18080, bearer(wrong), rejected),
        ('valid X-API-Key', 18080, xkey(key), 200 if since217 else 403),
        ('invalid X-API-Key', 18080, xkey(wrong), rejected),
        ('Bearer key, none configured', 18081, bearer(key), rejected),
        ('X-API-Key, none configured', 18081, xkey(key), rejected)):
        s, _, hd = req(port, 'app/version', h); check(name, s, want)
        if s == 401: check('  WWW-Authenticate is Bearer', (hd.get('WWW-Authenticate') or '').startswith('Bearer'), True)
finally:
    for q in procs: q.terminate()
    for q in procs:
        try: q.wait(15)
        except subprocess.TimeoutExpired: q.kill()
conf = open('keyed/qBittorrent/config/qBittorrent.conf').read()
check('dummy passwords were saved', conf.count('dummy-value'), 3)
print('failures:', failed)
sys.exit(bool(failed))
