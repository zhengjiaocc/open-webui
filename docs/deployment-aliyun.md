# Build, publish and deploy Open WebUI

Pushes to `zhengjiaocc/open-webui:main` build the standard Linux AMD64 image, run the DeepSeek compaction regression tests, and check startup, `/health` and the frontend in an isolated container. Only a successful image is pushed to Alibaba Cloud with both the commit SHA and `latest` tags. Pull requests only build and test.

The production job deploys the SHA tag to the `hb` server. GitHub repository secrets:

- `ALIYUN_REGISTRY`, `ALIYUN_NAME_SPACE`, `ALIYUN_REGISTRY_USER`, `ALIYUN_REGISTRY_PASSWORD`
- `DEPLOY_HOST`, `DEPLOY_PORT`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`

The image repository is `zhengjiao-app/open-webui-official`. Registry credentials are sent through stdin and used in a temporary Docker config. SSH verifies the pinned server host key. Production workflows are serialized; deployments also take a server-side lock.

The deployment requires the existing `open-webui-official` container, port `3001:8080`, bridge network, and `open-webui-official-data:/app/backend/data`. It refuses unexpected configurations. It pulls the new image before stopping the service, then backs up the full offline data volume to `/root/openwebui-deploy-backups/<timestamp>/data.tar.gz`. Container inspection metadata is stored privately alongside the backup.

The old container is renamed and kept stopped as `open-webui-official-rollback-<timestamp>`. The new container reuses the same data mounts and runtime environment overrides; Python, PATH and build metadata follow the new image defaults. Successful deployments retain the previous container and volume backup for manual rollback; no image or volume pruning is performed.

If the old image generated `.webui_secret_key` outside the volume, the deployment captures that existing key privately and passes it to the replacement as `WEBUI_SECRET_KEY`. This preserves login sessions and encrypted MCP/OAuth settings. Never print or commit that key.

If startup or validation fails, the new container is removed, its modified data is saved as `failed-data`, and the offline volume backup is restored before starting the old container. This also reverses startup database migrations. Backups contain application data and secrets: keep them private and monitor disk space.

To deploy manually, upload `scripts/deploy-open-webui.py` and supply the registry password on stdin over SSH. Do not put passwords in command arguments or Git. The script requires root and refuses deployment if another running container uses the data volume.
