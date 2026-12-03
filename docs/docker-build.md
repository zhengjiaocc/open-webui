# Docker 构建

当前流程构建标准 CPU 版 `linux/amd64` 镜像，保留本地文档处理、语音识别和向量检索依赖；不包含 CUDA 或 Ollama 服务。

## 本地构建与检查

在仓库根目录执行：

```bash
docker build --platform linux/amd64 \
  --build-arg BUILD_HASH="$(git rev-parse HEAD)" \
  --build-arg BUILD_CHANNEL=main \
  -t open-webui-local:dev .
bash scripts/docker-smoke-test.sh open-webui-local:dev
```

Docker 构建默认设置 Node 堆上限为 6144 MB，并关闭前端源码映射以降低内存和镜像体积。Docker 主机建议至少有 8 GiB 可用内存和足够磁盘空间。需要时用 `--build-arg NODE_BUILD_HEAP_MB=8192` 调整堆上限，或用 `--build-arg VITE_BUILD_SOURCEMAP=true` 生成源码映射。直接运行 `npm run build` 时仍默认使用上游的 12288 MB 堆上限及源码映射。

首次构建需要下载系统依赖、Python 包及 Hugging Face 模型，耗时取决于网络；后续构建会复用未变化的层。ONNX 的前端 CUDA 二进制下载已跳过。

检查脚本启动临时容器，验证 `/health` 与前端首页，然后删除临时容器。它不映射宿主机端口，也不挂载现有数据卷。

## GitHub Actions

`.github/workflows/docker.yaml` 在推送 `main`、向 `main` 提交 PR 或手动运行时构建同一标准镜像，使用 Actions 缓存，并执行启动检查。

流程暂不登录或推送任何镜像仓库，不需要仓库登录密钥。手动运行时勾选 `export_image`，可下载保留一天的 `open-webui-linux-amd64.tar.gz`；正常推送只验证构建。导入导出的镜像：

```bash
gunzip -c open-webui-linux-amd64.tar.gz | docker load
```

导入后的镜像标签为 `open-webui-local:ci`。后续确定镜像仓库后，再添加登录、目标标签和发布步骤。
