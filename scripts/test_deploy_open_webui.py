"""Test deployment success and migration rollback using an isolated simulated Docker runtime."""

import importlib.util
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

# The implementation uses flock on the Linux deployment host.
if sys.platform == 'win32':
    sys.modules.setdefault('fcntl', types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *_: None))

spec = importlib.util.spec_from_file_location('deploy', pathlib.Path(__file__).with_name('deploy-open-webui.py'))
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


class DeploymentTests(unittest.TestCase):
    def exercise(self, fail_health=False, volume='open-webui-official-data'):  # noqa: C901
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            data = root / 'volume'
            data.mkdir()
            (data / 'webui.db').write_text('original database')
            existing = {
                'Mounts': [
                    {'Destination': deploy.DATA_PATH, 'Type': 'volume', 'Name': volume, 'Source': str(data), 'RW': True}
                ],
                'HostConfig': {
                    'NetworkMode': 'bridge',
                    'PortBindings': {'8080/tcp': [{'HostIp': '', 'HostPort': '3001'}]},
                },
                'Image': 'old-image',
                'Config': {'Env': ['PATH=old-python', 'WEBUI_BUILD_HASH=old', 'ENABLE_OLLAMA_API=false']},
            }
            containers = {deploy.CONTAINER: existing}
            called = []

            def inspect(kind, name):
                if kind == 'container':
                    return containers[name]
                if kind == 'volume':
                    return {'Mountpoint': str(data)}
                if name == 'old-image':
                    return {'Config': {'Env': ['PATH=old-python', 'WEBUI_BUILD_HASH=old']}}
                return {'Id': 'new-image'}

            def run(command, **_kwargs):
                called.append(command)
                if command[:2] == ['tar', '-czf']:
                    with tarfile.open(command[2], 'w:gz') as archive:
                        archive.add(data, arcname='.')
                elif command[:2] == ['tar', '-xzf']:
                    with tarfile.open(command[2]) as archive:
                        for member in archive.getmembers():
                            if member.isfile():
                                destination = pathlib.Path(command[4]) / member.name
                                destination.parent.mkdir(parents=True, exist_ok=True)
                                destination.write_bytes(archive.extractfile(member).read())
                elif command[:2] == ['docker', 'rename']:
                    containers[command[3]] = containers.pop(command[2])
                elif command[:2] == ['docker', 'run']:
                    runtime = pathlib.Path(command[command.index('--env-file') + 1]).read_text()
                    self.assertEqual(runtime.strip(), 'ENABLE_OLLAMA_API=false\nWEBUI_SECRET_KEY=existing-secret')
                    containers[deploy.CONTAINER] = {**existing, 'Image': 'new-image'}
                    (data / 'webui.db').write_text('migrated database')
                    (data / 'migration-marker').write_text('new schema')
                elif command[:3] == ['docker', 'rm', '-f']:
                    containers.pop(command[3])
                elif command[:2] == ['docker', 'cp']:
                    pathlib.Path(command[3]).write_text('existing-secret\n')
                return subprocess.CompletedProcess(command, 0)

            args = [
                'deploy',
                '--image',
                'registry.example/team/webui:abcdef',
                '--registry',
                'registry.example',
                '--registry-user',
                'test',
            ]
            with (
                patch.object(deploy, 'BACKUPS', root / 'backups'),
                patch.object(deploy, 'inspect', side_effect=inspect),
                patch.object(deploy, 'run', side_effect=run),
                patch.object(deploy, 'wait_healthy', side_effect=[False, True] if fail_health else [True]),
                patch.object(deploy.os, 'geteuid', return_value=0, create=True),
                patch.object(deploy.shutil, 'disk_usage', return_value=shutil._ntuple_diskusage(10**12, 0, 10**12)),
                patch.object(deploy.subprocess, 'check_output', return_value=(deploy.CONTAINER + '\n')),
                patch.object(deploy.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)),
                patch.object(sys, 'argv', args),
                patch.object(sys, 'stdin', io.StringIO('registry password')),
            ):
                if volume != deploy.VOLUME:
                    with self.assertRaisesRegex(RuntimeError, 'volume missing'):
                        deploy.main()
                    self.assertEqual(called, [])
                    return
                if fail_health:
                    with self.assertRaisesRegex(RuntimeError, 'health validation'):
                        deploy.main()
                    self.assertEqual(containers[deploy.CONTAINER]['Image'], 'old-image')
                    self.assertEqual((data / 'webui.db').read_text(), 'original database')
                    self.assertFalse((data / 'migration-marker').exists())
                    self.assertEqual(len(list((root / 'backups').glob('*/failed-data/webui.db'))), 1)
                else:
                    deploy.main()
                    self.assertEqual(containers[deploy.CONTAINER]['Image'], 'new-image')
                    self.assertEqual(len(containers), 2)
                    snapshots = list((root / 'backups').glob('*/container.json'))
                    self.assertEqual(json.loads(snapshots[0].read_text())['Image'], 'old-image')
                self.assertEqual(list((root / 'backups').glob('*/runtime.env')), [])

    def test_success_keeps_backup_and_environment_overrides(self):
        self.exercise()

    def test_failed_startup_restores_database_before_old_container(self):
        self.exercise(fail_health=True)

    def test_wrong_volume_refused_before_stop(self):
        self.exercise(volume='unexpected')


if __name__ == '__main__':
    unittest.main()
