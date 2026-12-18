# Shared settings for the setup scripts. Source it, don't run it.
# shellcheck shell=bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SETUP_DIR="$REPO_ROOT/setup"
MANIFESTS="$SETUP_DIR/manifests"

# The two clusters. Every command in the course names its cluster explicitly.
MGMT_CTX="kind-capi-mgmt"
WL_KUBECONFIG="$REPO_ROOT/capi-checkout.kubeconfig"

# Pinned versions (validated December 2026).
KIND_NODE_IMAGE="kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
CAPI_VERSION="v1.14.4"
K8S_VERSION="v1.37.0"
CALICO_VERSION="v3.33.1"
CHECKOUT_IMAGE="ghcr.io/rummens/pluralsight-aiops-checkout-api:v1"

MGMT_KUBECONFIG="${MGMT_KUBECONFIG:-$HOME/.kube/config}"   # where kind writes its context

mgmt() { kubectl --kubeconfig "$MGMT_KUBECONFIG" --context "$MGMT_CTX" "$@"; }
wl() { kubectl --kubeconfig "$WL_KUBECONFIG" "$@"; }

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

need() {
  for tool in "$@"; do
    command -v "$tool" >/dev/null 2>&1 || { echo "missing tool: $tool (see README.md)" >&2; exit 1; }
  done
}

# wait_for <description> <timeout-seconds> <command...>
wait_for() {
  local what=$1 timeout=$2; shift 2
  local start=$SECONDS
  until "$@" >/dev/null 2>&1; do
    if (( SECONDS - start > timeout )); then
      echo "timed out after ${timeout}s waiting for: $what" >&2
      return 1
    fi
    sleep 5
  done
}
