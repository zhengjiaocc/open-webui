#!/usr/bin/env bash
set -euo pipefail

# Use an isolated disposable container, without any production volume or port.
image="${1:-open-webui-local:dev}"
container="open-webui-smoke-$$"
cleanup() {
  docker rm -f "$container" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker run -d --name "$container" \
  -e ENABLE_OLLAMA_API=false \
  -e OFFLINE_MODE=true \
  -e HF_HUB_OFFLINE=1 \
  "$image" >/dev/null

for ((attempt = 0; attempt < 150; attempt++)); do
  if docker exec "$container" curl --silent --fail http://localhost:8080/health | \
    docker exec -i "$container" python -c 'import json, sys; assert json.load(sys.stdin)["status"] is True' 2>/dev/null; then
    docker exec "$container" curl --silent --fail http://localhost:8080/ > /dev/null
    echo "Image startup, /health and frontend checks passed: $image"
    exit 0
  fi
  if [ "$(docker inspect --format '{{.State.Running}}' "$container")" != true ]; then
    break
  fi
  sleep 2
done

docker logs --tail 100 "$container"
echo "Image startup or health check failed: $image" >&2
exit 1
