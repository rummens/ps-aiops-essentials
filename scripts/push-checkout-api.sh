#!/usr/bin/env bash
# Maintainer only: builds ghcr.io/rummens/pluralsight-aiops-checkout-api:v1 (amd64+arm64)
# from app/checkout-api and pushes it. Learners pull the published image; they never run this.
# Usage: GITHUB_TOKEN=... scripts/push-checkout-api.sh   (or run it bare and paste the token)
# Token needs scope write:packages.
set -euo pipefail

REPO_ROOT=$(cd "$(dirname "$0")/.." && pwd)
IMAGE=ghcr.io/rummens/pluralsight-aiops-checkout-api:v1
GH_USER=rummens

if [ -z "${GITHUB_TOKEN:-}" ]; then
  read -rsp "GitHub token (write:packages): " GITHUB_TOKEN; echo
fi

printf '%s' "$GITHUB_TOKEN" | docker login ghcr.io -u "$GH_USER" --password-stdin

# Multi-platform push needs a docker-container builder.
docker buildx inspect ghcr-builder >/dev/null 2>&1 \
  || docker buildx create --name ghcr-builder --driver docker-container >/dev/null

# Files in the image must be world-readable (the container runs as UID 65534).
chmod -R go+rX "$REPO_ROOT/app/checkout-api"

docker buildx build --builder ghcr-builder \
  --platform linux/amd64,linux/arm64 \
  -t "$IMAGE" --push "$REPO_ROOT/app/checkout-api"

docker buildx imagetools inspect "$IMAGE"
echo
echo "Pushed. A new package is PRIVATE: make it public at"
echo "  https://github.com/users/$GH_USER/packages/container/pluralsight-aiops-checkout-api/settings"
echo "Check anonymous pull:  docker logout ghcr.io && docker pull $IMAGE"
