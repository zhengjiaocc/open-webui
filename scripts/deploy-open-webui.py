#!/usr/bin/env python3
"""Deploy a tested SHA-tagged image with an offline volume backup and automatic rollback."""

import argparse
import fcntl
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

CONTAINER = 'open-webui-official'
VOLUME = 'open-webui-official-data'
DATA_PATH = '/app/backend/data'
BACKUPS = pathlib.Path('/root/openwebui-deploy-backups')


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def inspect(kind, name):
    return json.loads(subprocess.check_output(['docker', kind, 'inspect', name]))[0]


def wait_healthy(timeout=360):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = inspect('container', CONTAINER)['State']
        if not state['Running']:
            return False
        try:
            with urllib.request.urlopen('http://127.0.0.1:3001/health', timeout=3) as response:
                if json.load(response).get('status') is True:
                    with urllib.request.urlopen('http://127.0.0.1:3001/', timeout=5) as frontend:
                        if frontend.status == 200:
                            return True
        except Exception:
            pass
        time.sleep(3)
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', required=True)
    parser.add_argument('--registry', required=True)
    parser.add_argument('--registry-user', required=True)
    args = parser.parse_args()
    if not args.image.startswith(args.registry + '/') or args.image.endswith(':latest'):
        parser.error('Deploy an explicit immutable commit tag in the configured registry.')
    if os.geteuid() != 0:
        parser.error('Run as root to back up the Docker volume without changing its ownership.')

    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    with (BACKUPS / 'deploy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy(args)


def deploy(args):  # noqa: C901 - Keep the backup/deploy/rollback transaction visible in one place.
    existing = inspect('container', CONTAINER)
    mounts = existing['Mounts']
    data = next((mount for mount in mounts if mount['Destination'] == DATA_PATH), None)
    if not data or data.get('Name') != VOLUME or data['Type'] != 'volume' or not data['RW']:
        raise RuntimeError('Expected writable named data volume missing; refusing deployment.')
    consumers = subprocess.check_output(
        ['docker', 'ps', '--filter', f'volume={VOLUME}', '--format', '{{.Names}}'], text=True
    ).splitlines()
    if consumers != [CONTAINER]:
        raise RuntimeError('Unexpected active volume consumers; refusing deployment.')
    if existing['HostConfig']['NetworkMode'] != 'bridge':
        raise RuntimeError('Review custom network configuration before deploying.')
    if existing['HostConfig']['PortBindings'] != {'8080/tcp': [{'HostIp': '', 'HostPort': '3001'}]}:
        raise RuntimeError('Review custom published ports before deploying.')

    # Pull before stopping the service. A tested image already loaded locally can
    # be deployed without registry credentials (for example, after preprod use).
    local_image = subprocess.run(
        ['docker', 'image', 'inspect', args.image], capture_output=True, text=True
    )
    if local_image.returncode:
        password = sys.stdin.read()
        if not password:
            raise RuntimeError('Registry password must be supplied on stdin.')
        with tempfile.TemporaryDirectory(prefix='webui-registry-') as auth_dir:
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
    new_image = inspect('image', args.image)
    volume_path = pathlib.Path(data['Source']).resolve()
    if volume_path != pathlib.Path(inspect('volume', VOLUME)['Mountpoint']).resolve():
        raise RuntimeError('Volume mountpoint mismatch.')
    size = sum(path.stat().st_size for path in volume_path.rglob('*') if path.is_file() and not path.is_symlink())
    if shutil.disk_usage(BACKUPS).free < max(1024**3, size * 2 + 512 * 1024**2):
        raise RuntimeError('Not enough free disk space for backup and rollback.')

    stamp = time.strftime('%Y%m%d-%H%M%S')
    backup_dir = BACKUPS / stamp
    backup_dir.mkdir(mode=0o700)
    backup_name = CONTAINER + '-rollback-' + stamp
    snapshot = backup_dir / 'container.json'
    snapshot.write_text(json.dumps(existing), encoding='utf-8')
    snapshot.chmod(0o600)
    archive = backup_dir / 'data.tar.gz'
    old_image = inspect('image', existing['Image'])
    base_env = dict(value.split('=', 1) for value in old_image['Config'].get('Env') or [])
    # Keep runtime overrides, while letting the new image supply its own Python/build defaults.
    override_env = [
        value
        for value in existing['Config'].get('Env') or []
        if base_env.get(value.split('=', 1)[0]) != value.split('=', 1)[1]
    ]
    if any('\n' in value or '\r' in value for value in override_env):
        raise RuntimeError('Multiline runtime environment needs an explicit deployment configuration.')
    env_file = backup_dir / 'runtime.env'
    # Older images generated this key in the container's writable layer, outside the volume.
    # Preserve it before recreating the container, otherwise OAuth/session ciphertext is unreadable.
    effective_env = dict(value.split('=', 1) for value in existing['Config'].get('Env') or [])
    if not effective_env.get('WEBUI_SECRET_KEY') and not effective_env.get('WEBUI_JWT_SECRET_KEY'):
        secret_file = backup_dir / 'webui-secret-key'
        key_path = effective_env.get('WEBUI_SECRET_KEY_FILE') or '/app/backend/.webui_secret_key'
        run(['docker', 'cp', f'{CONTAINER}:{key_path}', str(secret_file)], stdout=subprocess.DEVNULL)
        secret_file.chmod(0o600)
        secret = secret_file.read_text(encoding='utf-8').strip()
        if not secret or '\n' in secret or '\r' in secret:
            raise RuntimeError('Invalid existing WebUI secret key; refusing deployment.')
        override_env = [value for value in override_env if not value.startswith('WEBUI_SECRET_KEY=')]
        override_env.append('WEBUI_SECRET_KEY=' + secret)
    env_file.write_text('\n'.join(override_env) + '\n', encoding='utf-8')
    env_file.chmod(0o600)
    stopped = renamed = created = False
    try:
        run(['docker', 'stop', '--time', '60', CONTAINER], stdout=subprocess.DEVNULL)
        stopped = True
        run(['tar', '-czf', str(archive), '-C', str(volume_path), '.'])
        archive.chmod(0o600)
        run(['tar', '-tzf', str(archive)], stdout=subprocess.DEVNULL)
        run(['docker', 'rename', CONTAINER, backup_name])
        renamed = True
        command = [
            'docker',
            'run',
            '-d',
            '--name',
            CONTAINER,
            '--restart',
            'unless-stopped',
            '-p',
            '3001:8080',
            '--env-file',
            str(env_file),
            '--volumes-from',
            backup_name,
        ]
        for host in existing['HostConfig'].get('ExtraHosts') or []:
            command += ['--add-host', host]
        run([*command, args.image], stdout=subprocess.DEVNULL)
        created = True
        if not wait_healthy():
            raise RuntimeError('New container failed startup/frontend/health validation.')
        actual = inspect('container', CONTAINER)
        if actual['Image'] != new_image['Id']:
            raise RuntimeError('Running image differs from tested deployment image.')
        if not any(m.get('Name') == VOLUME and m['Destination'] == DATA_PATH for m in actual['Mounts']):
            raise RuntimeError('Data volume validation failed.')
        print(f'DEPLOYED image={args.image} backup={backup_dir} rollback_container={backup_name}', flush=True)
    except Exception:
        if renamed:
            # docker run can create a failed container even when it returns nonzero.
            current = subprocess.run(['docker', 'container', 'inspect', CONTAINER], capture_output=True)
            if created or current.returncode == 0:
                run(['docker', 'rm', '-f', CONTAINER], stdout=subprocess.DEVNULL)
                failed = backup_dir / 'failed-data'
                failed.mkdir(mode=0o700)
                for path in volume_path.iterdir():
                    shutil.move(str(path), str(failed / path.name))
                run(['tar', '-xzf', str(archive), '-C', str(volume_path)])
            run(['docker', 'rename', backup_name, CONTAINER])
        if stopped:
            run(['docker', 'start', CONTAINER], stdout=subprocess.DEVNULL)
            print(f'ROLLED BACK; old service healthy={wait_healthy()} backup={backup_dir}', flush=True)
        raise
    finally:
        env_file.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
