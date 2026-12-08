"""Exercise timeout recovery and safe publication ordering without a registry."""

import importlib.util
import os
import pathlib
import subprocess
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('publish', pathlib.Path(__file__).with_name('publish-docker-image.py'))
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)


class PublishTests(unittest.TestCase):
    def test_timeout_then_success(self):
        command = ['docker', 'push', 'test/image:sha']
        with patch.object(
            publish.subprocess, 'run', side_effect=[subprocess.TimeoutExpired(command, 480), None]
        ) as run:
            with patch.object(publish.time, 'sleep'):
                publish.retry(command, timeout=480)
        self.assertEqual(run.call_count, 2)
        self.assertTrue(all(call.kwargs['timeout'] == 480 for call in run.call_args_list))

    def test_failed_login_reuses_password_without_logging_it(self):
        command = ['docker', 'login', 'test', '--password-stdin']
        with patch.object(
            publish.subprocess, 'run', side_effect=[subprocess.CalledProcessError(1, command), None]
        ) as run:
            with patch.object(publish.time, 'sleep'), patch('builtins.print') as output:
                publish.retry(command, timeout=30, input='secret-test-password')
        self.assertEqual([call.kwargs['input'] for call in run.call_args_list], ['secret-test-password'] * 2)
        self.assertNotIn('secret-test-password', str(output.call_args_list))

    def exercise_publish(self, fail_push=False, publish_latest=True):
        commands = []

        def run(command, **kwargs):
            commands.append(command)
            if fail_push and command[1] == 'push':
                raise subprocess.TimeoutExpired(command, kwargs['timeout'])

        env = {
            'REGISTRY': 'registry.test',
            'IMAGE_NAME': 'test/image',
            'GITHUB_SHA': 'test-sha',
            'REGISTRY_USER': 'test-user',
            'REGISTRY_PASSWORD': 'test-password',
            'PUBLISH_LATEST': str(publish_latest).lower(),
        }
        with patch.dict(os.environ, env), patch.object(publish.subprocess, 'run', side_effect=run):
            with patch.object(publish.time, 'sleep'):
                if fail_push:
                    with self.assertRaises(RuntimeError):
                        publish.main()
                else:
                    publish.main()
        return commands

    def test_immutable_tag_before_latest_and_logout(self):
        commands = self.exercise_publish()
        self.assertEqual(
            [cmd[2] for cmd in commands if cmd[1] == 'push'],
            ['registry.test/test/image:test-sha', 'registry.test/test/image:latest'],
        )
        self.assertEqual(commands[-1], ['docker', 'logout', 'registry.test'])

    def test_failed_push_is_bounded_and_does_not_publish_latest(self):
        commands = self.exercise_publish(fail_push=True)
        self.assertEqual(len([cmd for cmd in commands if cmd[1] == 'push']), 3)
        self.assertFalse(any(':latest' in part for cmd in commands for part in cmd))
        self.assertEqual(commands[-1], ['docker', 'logout', 'registry.test'])

    def test_preproduction_never_advances_latest(self):
        commands = self.exercise_publish(publish_latest=False)
        self.assertEqual(
            [cmd[2] for cmd in commands if cmd[1] == 'push'],
            ['registry.test/test/image:test-sha'],
        )
        self.assertFalse(any(':latest' in part for cmd in commands for part in cmd))


if __name__ == '__main__':
    unittest.main()
