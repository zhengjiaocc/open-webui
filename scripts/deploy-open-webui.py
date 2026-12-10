#!/usr/bin/env python3
"""Pull a tested image and recreate the production container on the existing data volume."""

import argparse
import fcntl
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

CONTAINER = 'open-webui-official'
VOLUME = 'open-webui-official-data'
DATA_PATH = '/app/backend/data'
DEPLOY_LOCK = pathlib.Path('/run/lock/openwebui-deploy.lock')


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
        parser.error('Run as root to recreate the production Docker container.')

    DEPLOY_LOCK.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with DEPLOY_LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy(args)


def deploy(args):
    existing = inspect('container', CONTAINER)
    data = next((mount for mount in existing['Mounts'] if mount['Destination'] == DATA_PATH), None)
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

    volume_path = pathlib.Path(data['Source']).resolve()
    if volume_path != pathlib.Path(inspect('volume', VOLUME)['Mountpoint']).resolve():
        raise RuntimeError('Volume mountpoint mismatch.')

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
    old_image_id = existing['Image']
    base_env = dict(value.split('=', 1) for value in (inspect('image', old_image_id)['Config'].get('Env') or []))
    # Preserve explicit runtime overrides and the generated secret key from legacy deployments.
    override_env = [
        value
        for value in existing['Config'].get('Env') or []
        if base_env.get(value.split('=', 1)[0]) != value.split('=', 1)[1]
    ]
    if any('\n' in value or '\r' in value for value in override_env):
        raise RuntimeError('Multiline runtime environment needs an explicit deployment configuration.')
    effective_env = dict(value.split('=', 1) for value in existing['Config'].get('Env') or [])
    if not effective_env.get('WEBUI_SECRET_KEY') and not effective_env.get('WEBUI_JWT_SECRET_KEY'):
        with tempfile.TemporaryDirectory(prefix='webui-secret-') as secret_dir:
            secret_file = pathlib.Path(secret_dir) / 'secret'
            key_path = effective_env.get('WEBUI_SECRET_KEY_FILE') or '/app/backend/.webui_secret_key'
            run(['docker', 'cp', f'{CONTAINER}:{key_path}', str(secret_file)], stdout=subprocess.DEVNULL)
            secret = secret_file.read_text(encoding='utf-8').strip()
        if not secret or '\n' in secret or '\r' in secret:
            raise RuntimeError('Invalid existing WebUI secret key; refusing deployment.')
        override_env = [value for value in override_env if not value.startswith('WEBUI_SECRET_KEY=')]
        override_env.append('WEBUI_SECRET_KEY=' + secret)

    with tempfile.TemporaryDirectory(prefix='webui-runtime-') as runtime_dir:
        env_file = pathlib.Path(runtime_dir) / 'runtime.env'
        env_file.write_text('\n'.join(override_env) + '\n', encoding='utf-8')
        env_file.chmod(0o600)
        run(['docker', 'rm', '-f', CONTAINER], stdout=subprocess.DEVNULL)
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
            '-v',
            f'{VOLUME}:{DATA_PATH}',
        ]
        for host in existing['HostConfig'].get('ExtraHosts') or []:
            command += ['--add-host', host]
        run([*command, args.image], stdout=subprocess.DEVNULL)

    if not wait_healthy():
        raise RuntimeError('New production container failed startup/frontend/health validation.')
    actual = inspect('container', CONTAINER)
    if actual['Image'] != new_image['Id']:
        raise RuntimeError('Running image differs from the published deployment image.')
    if not any(mount.get('Name') == VOLUME and mount['Destination'] == DATA_PATH for mount in actual['Mounts']):
        raise RuntimeError('Data volume validation failed.')

    # Remove superseded production tags only after the replacement is healthy.
    repository = args.image.rsplit(':', 1)[0]
    container_ids = subprocess.check_output(['docker', 'ps', '-aq'], text=True).splitlines()
    used_image_ids = {inspect('container', container_id)['Image'] for container_id in container_ids if container_id}
    for line in subprocess.check_output(
        ['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}', repository], text=True
    ).splitlines():
        image_id = inspect('image', line)['Id']
        if line != args.image and image_id not in used_image_ids:
            subprocess.run(['docker', 'image', 'rm', line], check=False, stdout=subprocess.DEVNULL)
    print(f'DEPLOYED image={args.image}; production data volume preserved; old production images removed', flush=True)


if __name__ == '__main__':
    main()
