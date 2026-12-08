#!/usr/bin/env python3
"""Deploy a tested image to an isolated clone of production data."""

import argparse
import fcntl
import json
import os
import pathlib
import shlex
import shutil
import secrets
import socket
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import time

PRODUCTION = 'open-webui-official'
PRODUCTION_VOLUME = 'open-webui-official-data'
PREPROD = 'openwebui-v014-preprod'
PREPROD_VOLUME = 'openwebui-v014-preprod-data'
PREPROD_NETWORK = 'openwebui-v014-preprod-net'
DATA_PATH = '/app/backend/data'
PREPROD_DIR = pathlib.Path('/root/openwebui-v014-preprod')
PREPROD_URL = 'https://pre-chat.zhengjiao.cc'
PRESERVED_TABLES = ('chat', 'chat_message', 'file', 'user', 'model', 'memory', 'automation')
HOST_PROXY_SCRIPT = pathlib.Path('/usr/local/sbin/openwebui-v014-preprod-proxy.py')
HOST_PROXY_UNIT = pathlib.Path('/etc/systemd/system/openwebui-v014-preprod-proxy.service')


def run(args, **kwargs):
    check = kwargs.pop('check', True)
    return subprocess.run(args, check=check, **kwargs)


def inspect(kind, name):
    return json.loads(subprocess.check_output(['docker', kind, 'inspect', name]))[0]


def clone_database(container: str, destination: pathlib.Path) -> None:
    # sqlite backup() obtains a consistent online snapshot without stopping production.
    python = (
        'import sqlite3; '
        "src=sqlite3.connect('file:/app/backend/data/webui.db?mode=ro',uri=True); "
        "dst=sqlite3.connect('/tmp/openwebui-preprod.db'); "
        'src.backup(dst); dst.close(); src.close()'
    )
    run(['docker', 'exec', container, 'python', '-c', python])
    run(['docker', 'cp', f'{container}:/tmp/openwebui-preprod.db', str(destination)])
    run(['docker', 'exec', container, 'rm', '-f', '/tmp/openwebui-preprod.db'], stdout=subprocess.DEVNULL)
    with sqlite3.connect(f'file:{destination}?mode=ro', uri=True) as db:
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Production SQLite snapshot failed integrity_check.')
        counts = {table: db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0] for table in PRESERVED_TABLES}
    (PREPROD_DIR / 'expected-counts.json').write_text(json.dumps(counts), encoding='utf-8')


def copy_data_files(source_volume: str, directory: pathlib.Path) -> pathlib.Path:
    archive = directory / 'data-files.tar.gz'
    code = r"""
import os, tarfile
with tarfile.open('/backup/data-files.tar.gz','w:gz',compresslevel=1) as archive:
    for root, dirs, files in os.walk('/source', followlinks=False):
        dirs[:] = [d for d in dirs if d not in {'webui.db','webui.db-wal','webui.db-shm'}]
        for name in files:
            path=os.path.join(root,name)
            relative=os.path.relpath(path,'/source')
            if relative in {'webui.db','webui.db-wal','webui.db-shm'}: continue
            if os.path.islink(path): continue
            archive.add(path,arcname=relative,recursive=False)
"""
    run(
        [
            'docker',
            'run',
            '--rm',
            '--network',
            'none',
            '-v',
            f'{source_volume}:/source:ro',
            '-v',
            f'{directory}:/backup',
            'python:3.12-slim',
            'python',
            '-c',
            code,
        ]
    )
    run(['tar', '-tzf', str(archive)], stdout=subprocess.DEVNULL)
    return archive


def prepare_clone(volume: str, database: pathlib.Path, archive: pathlib.Path) -> None:
    run(['docker', 'volume', 'create', volume], stdout=subprocess.DEVNULL)
    restore = r"""
import json, os, shutil, sqlite3, tarfile, time
with tarfile.open('/backup/data-files.tar.gz','r:gz') as src:
    for member in src:
        name=os.path.normpath(member.name)
        if name in {'.',''}: continue
        if name.startswith('/') or name == '..' or name.startswith('../'):
            raise RuntimeError('Unsafe member in production data archive')
        src.extract(member,'/data',filter='data')
shutil.copy2('/backup/before-migration.db','/data/webui.db')
db=sqlite3.connect('/data/webui.db',timeout=30)
db.execute('PRAGMA busy_timeout=30000')
disabled=['automations.enable','automations.webhooks.enable','calendar.enable',
          'calendar.subscriptions.enable','calendar.publishing.enable',
          'calendar.caldav.enable','notifications.enable']
for key in disabled:
    db.execute('INSERT INTO config(key,value,updated_at) VALUES(?,?,?) '
               'ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at',
               (key,json.dumps(False),int(time.time())))
db.execute('UPDATE automation SET is_active=0,next_run_at=NULL')
db.execute('UPDATE chat SET timer_at=NULL WHERE timer_at IS NOT NULL')
db.execute('INSERT INTO config(key,value,updated_at) VALUES(?,?,?) '
           'ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at',
           ('webui.url',json.dumps('https://pre-chat.zhengjiao.cc'),int(time.time())))
db.commit()
assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
assert db.execute('SELECT count(*) FROM automation WHERE is_active=1').fetchone()[0]==0
assert db.execute('SELECT count(*) FROM chat WHERE timer_at IS NOT NULL').fetchone()[0]==0
db.close()
"""
    run(
        [
            'docker',
            'run',
            '--rm',
            '--network',
            'none',
            '-v',
            f'{volume}:/data',
            '-v',
            f'{database.parent}:/backup:ro',
            'python:3.12-slim',
            'python',
            '-c',
            restore,
        ]
    )


def configure_host_proxy(upstream_ip: str) -> None:
    # Docker does not install published-port NAT rules for internal networks.
    # Keep the container offline and relay only the requested HTTP port on the host.
    proxy_source = '''#!/usr/bin/env python3
import socket
import socketserver
import threading

UPSTREAM = ("UPSTREAM_IP", 8080)

def relay(source, destination):
    try:
        while True:
            block = source.recv(65536)
            if not block:
                break
            destination.sendall(block)
    except OSError:
        pass
    finally:
        try:
            destination.shutdown(socket.SHUT_WR)
        except OSError:
            pass

class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            upstream = socket.create_connection(UPSTREAM, timeout=10)
        except OSError:
            return
        with upstream:
            left = threading.Thread(target=relay, args=(self.request, upstream), daemon=True)
            right = threading.Thread(target=relay, args=(upstream, self.request), daemon=True)
            left.start()
            right.start()
            left.join()
            right.join()

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

with Server(("0.0.0.0", 3002), Handler) as server:
    server.serve_forever()
'''.replace('UPSTREAM_IP', upstream_ip)
    HOST_PROXY_SCRIPT.write_text(proxy_source, encoding='utf-8')
    HOST_PROXY_SCRIPT.chmod(0o755)
    HOST_PROXY_UNIT.write_text(
        '''[Unit]
Description=Open WebUI isolated preproduction TCP proxy
After=docker.service network-online.target
Requires=docker.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /usr/local/sbin/openwebui-v014-preprod-proxy.py
Restart=always
RestartSec=2
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
''',
        encoding='utf-8',
    )
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'enable', '--now', 'openwebui-v014-preprod-proxy.service'])
    run(['systemctl', 'restart', 'openwebui-v014-preprod-proxy.service'])
    if shutil.which('ufw'):
        run(['ufw', 'allow', '3002/tcp', 'comment', 'Open WebUI preproduction NAT'])
    ready = False
    for _ in range(20):
        try:
            with socket.create_connection(('127.0.0.1', 3002), timeout=2) as connection:
                connection.sendall(b'GET /health HTTP/1.0\r\nHost: localhost\r\n\r\n')
                ready = connection.recv(256).startswith(b'HTTP/')
            if ready:
                break
        except OSError:
            time.sleep(1)
    if not ready:
        raise RuntimeError('Host TCP proxy on port 3002 did not return an HTTP response.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', required=True)
    parser.add_argument('--registry', required=True)
    parser.add_argument('--registry-user', required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run as root.')
    if not args.image.startswith(args.registry + '/') or args.image.endswith(':latest'):
        parser.error('Preproduction requires an immutable commit-tagged image.')

    PREPROD_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (PREPROD_DIR / 'deploy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy(args)


def deploy(args):
    existing = inspect('container', PRODUCTION)
    source = next((mount for mount in existing['Mounts'] if mount['Destination'] == DATA_PATH), None)
    if not source or source.get('Name') != PRODUCTION_VOLUME or source['Type'] != 'volume':
        raise RuntimeError('Production data volume differs from the expected named volume.')
    if not existing['State']['Running'] or existing['State'].get('Health', {}).get('Status') != 'healthy':
        raise RuntimeError('Production must remain healthy before making its snapshot.')
    # Keep room for the tested image, a private copy of the data, and recovery headroom.
    if shutil.disk_usage('/').free < 5 * 1024**3:
        raise RuntimeError('Less than 5 GiB free on root; refusing to load preproduction image/data.')

    # A previous preview can be replaced, but only if it is the sole consumer of its clone volume.
    containers = subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True).splitlines()
    if PREPROD in containers:
        existing_preprod = inspect('container', PREPROD)
        if any(m.get('Name') != PREPROD_VOLUME for m in existing_preprod['Mounts'] if m.get('Type') == 'volume'):
            raise RuntimeError('Existing preview uses an unexpected volume; refusing to replace it.')
        run(['docker', 'rm', '-f', PREPROD], stdout=subprocess.DEVNULL)
    remaining_containers = subprocess.check_output(
        ['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True
    ).splitlines()
    for name in remaining_containers:
        for mount in inspect('container', name)['Mounts']:
            if mount.get('Name') == PREPROD_VOLUME:
                raise RuntimeError(f'Preproduction clone volume is also mounted by {name}.')

    password = sys.stdin.read()
    if not password:
        raise RuntimeError('Registry password must be supplied on stdin.')
    with tempfile.TemporaryDirectory(prefix='webui-preprod-registry-') as auth_dir:
        env = {**os.environ, 'DOCKER_CONFIG': auth_dir}
        run(
            ['docker', 'login', args.registry, '--username', args.registry_user, '--password-stdin'],
            input=password,
            text=True,
            env=env,
            stdout=subprocess.DEVNULL,
        )
        password = ''
        run(['docker', 'pull', args.image], env=env)
    if shutil.disk_usage('/').free < 3 * 1024**3:
        raise RuntimeError('Less than 3 GiB remain after image pull; refusing to copy production data.')
    image = inspect('image', args.image)
    db_path = PREPROD_DIR / 'before-migration.db'
    clone_database(PRODUCTION, db_path)
    archive = copy_data_files(PRODUCTION_VOLUME, PREPROD_DIR)

    # Refresh only our dedicated clone volume; never mount or mutate the production volume.
    if PREPROD_VOLUME in subprocess.check_output(['docker', 'volume', 'ls', '-q'], text=True).splitlines():
        run(['docker', 'volume', 'rm', PREPROD_VOLUME], stdout=subprocess.DEVNULL)
    prepare_clone(PREPROD_VOLUME, db_path, archive)

    env_path = PREPROD_DIR / 'runtime.env'
    runtime = pathlib.Path('/root/openwebui-v014-preprod/runtime.env')
    if not runtime.is_file():
        runtime.write_text(f'WEBUI_SECRET_KEY={secrets.token_urlsafe(48)}\n', encoding='utf-8')
        runtime.chmod(0o600)
    secret = next(
        (line.split('=', 1)[1] for line in runtime.read_text().splitlines() if line.startswith('WEBUI_SECRET_KEY=')),
        '',
    )
    if len(secret) < 32:
        raise RuntimeError('Clone-only WEBUI_SECRET_KEY is invalid.')
    env_path.write_text(
        '\n'.join(
            [
                f'WEBUI_SECRET_KEY={secret}',
                'WEBUI_AUTH=true',
                'WEBUI_URL=https://pre-chat.zhengjiao.cc',
                'OFFLINE_MODE=true',
                'ENABLE_VERSION_UPDATE_CHECK=false',
                'ENABLE_AUTOMATIONS=false',
                'ENABLE_AUTOMATION_WEBHOOKS=false',
                'ENABLE_CALENDAR=false',
                'ENABLE_CALENDAR_SUBSCRIPTIONS=false',
                'ENABLE_CALENDAR_PUBLISHING=false',
                'ENABLE_CALENDAR_CALDAV=false',
                'ENABLE_NOTIFICATIONS=false',
                'ENABLE_TOOL_SERVERS=false',
                'ENABLE_TASKS=false',
            ]
        )
        + '\n',
        encoding='utf-8',
    )
    env_path.chmod(0o600)
    network_ids = subprocess.check_output(
        ['docker', 'network', 'ls', '-q', '--filter', f'name={PREPROD_NETWORK}'], text=True
    ).splitlines()
    if not network_ids:
        run(['docker', 'network', 'create', '--internal', PREPROD_NETWORK], stdout=subprocess.DEVNULL)
    elif len(network_ids) != 1:
        raise RuntimeError('Multiple similarly named preproduction networks; refusing to guess.')
    else:
        existing_network = inspect('network', PREPROD_NETWORK)
        if existing_network.get('Name') != PREPROD_NETWORK or not existing_network.get('Internal'):
            raise RuntimeError('Existing preproduction network is not the expected internal network.')
    try:
        run(
            [
                'docker',
                'run',
                '-d',
                '--name',
                PREPROD,
                '--restart',
                'unless-stopped',
                '--network',
                PREPROD_NETWORK,
                '-p',
                '0.0.0.0:3002:8080',
                '--env-file',
                str(env_path),
                '-v',
                f'{PREPROD_VOLUME}:{DATA_PATH}',
                args.image,
            ],
            stdout=subprocess.DEVNULL,
        )
        # Keep automation side effects disabled, but allow the preview to reach
        # configured model providers. The internal network alone blocks DNS/egress.
        run(['docker', 'network', 'connect', 'bridge', PREPROD])
        healthy = False
        for _ in range(180):
            state = inspect('container', PREPROD)['State']
            if not state['Running']:
                break
            if state.get('Health', {}).get('Status') == 'healthy':
                healthy = True
                break
            time.sleep(2)
        if not healthy:
            raise RuntimeError('Preproduction container did not pass Docker health check.')
        actual = inspect('container', PREPROD)
        mounts = actual['Mounts']
        if actual['Image'] != image['Id']:
            raise RuntimeError('Preproduction image ID differs from the tested SHA image.')
        if not any(m.get('Name') == PREPROD_VOLUME and m['Destination'] == DATA_PATH for m in mounts):
            raise RuntimeError('Preproduction data-volume validation failed.')
        if any(m.get('Name') == PRODUCTION_VOLUME for m in mounts):
            raise RuntimeError('Preproduction unexpectedly mounts the production volume.')
        port = actual['HostConfig']['PortBindings']['8080/tcp'][0]
        if port != {'HostIp': '0.0.0.0', 'HostPort': '3002'}:
            raise RuntimeError('Preproduction port is not published on all interfaces at 3002.')
        network = inspect('network', PREPROD_NETWORK)
        if not network.get('Internal'):
            raise RuntimeError('Preproduction network must be Docker-internal with outbound access disabled.')
        network_config = actual['NetworkSettings']['Networks'].get(PREPROD_NETWORK)
        if not network_config or not network_config.get('IPAddress'):
            raise RuntimeError('Preproduction container has no address on its internal network.')
        if 'bridge' not in actual['NetworkSettings']['Networks']:
            raise RuntimeError('Preproduction container is not connected to the model-provider network.')
        configure_host_proxy(network_config['IPAddress'])
        verify = r"""
import json,sqlite3
expected=json.load(open('/backup/expected-counts.json'))
db=sqlite3.connect('file:/app/backend/data/webui.db?mode=ro',uri=True)
counts={table:db.execute('SELECT count(*) FROM "'+table+'"').fetchone()[0] for table in expected}
assert counts==expected,(counts,expected)
assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
assert db.execute("SELECT count(*) FROM config WHERE key LIKE 'task.%'").fetchone()[0]==0
for key in ['automations.enable','automations.webhooks.enable','calendar.enable',
            'calendar.subscriptions.enable','calendar.publishing.enable',
            'calendar.caldav.enable','notifications.enable']:
    row=db.execute('SELECT value FROM config WHERE key=?',(key,)).fetchone()
    assert row is not None and json.loads(row[0]) is False,(key,row)
assert json.loads(db.execute("SELECT value FROM config WHERE key='webui.url'").fetchone()[0])=='https://pre-chat.zhengjiao.cc'
assert db.execute('SELECT count(*) FROM automation WHERE is_active=1').fetchone()[0]==0
assert db.execute('SELECT count(*) FROM chat WHERE timer_at IS NOT NULL').fetchone()[0]==0
print(json.dumps({'preserved_counts':counts,'revision':db.execute('SELECT version_num FROM alembic_version').fetchone()[0]}))
"""
        validation = subprocess.run(
            [
                'docker',
                'run',
                '--rm',
                '--network',
                'none',
                '-v',
                f'{PREPROD_VOLUME}:{DATA_PATH}:ro',
                '-v',
                f'{PREPROD_DIR}:/backup:ro',
                'python:3.12-slim',
                'python',
                '-c',
                verify,
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if validation.returncode:
            raise RuntimeError(
                f'Preproduction data validation failed: {validation.stdout}{validation.stderr}'
            )
        print(
            f'PREPROD_READY image={args.image} url={PREPROD_URL} validation={validation.stdout.strip()}',
            flush=True,
        )
    except Exception:
        run(['docker', 'rm', '-f', PREPROD], stdout=subprocess.DEVNULL, check=False)
        raise
    finally:
        env_path.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
