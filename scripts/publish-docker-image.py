"""Publish the tested local image with bounded registry operations and retries."""

import os
import subprocess
import time


def retry(command, *, timeout, input=None, attempts=3):
    for attempt in range(1, attempts + 1):
        print(f'Running {command[0]} {command[1]} (attempt {attempt}/{attempts}, timeout {timeout}s)', flush=True)
        try:
            subprocess.run(command, input=input, text=True, check=True, timeout=timeout)
            return
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
            reason = 'timed out' if isinstance(error, subprocess.TimeoutExpired) else f'exited with {error.returncode}'
            print(f'::warning::{command[0]} {command[1]} {reason}', flush=True)
            if attempt == attempts:
                raise RuntimeError(f'{command[0]} {command[1]} failed after {attempts} attempts') from None
            time.sleep(10 * attempt)


def main():
    registry = os.environ['REGISTRY']
    image = f'{registry}/{os.environ["IMAGE_NAME"]}'
    sha = os.environ['GITHUB_SHA']
    password = os.environ['REGISTRY_PASSWORD']
    user = os.environ['REGISTRY_USER']
    try:
        retry(['docker', 'login', registry, '--username', user, '--password-stdin'], timeout=30, input=password)
        tags = (sha, 'latest') if os.environ.get('PUBLISH_LATEST', 'true').lower() == 'true' else (sha,)
        for tag in tags:
            target = f'{image}:{tag}'
            subprocess.run(['docker', 'tag', 'open-webui-local:ci', target], check=True, timeout=30)
            # Publish the immutable deployment tag first. Never advance latest if that fails.
            retry(
                ['docker', 'push', target],
                timeout=1800 if tag == sha else 90,
                attempts=4 if tag == sha else 3,
            )
    finally:
        try:
            subprocess.run(['docker', 'logout', registry], check=False, timeout=15, stdout=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass


if __name__ == '__main__':
    main()
