#!/usr/bin/env bash
# Deletes the whole lab: workload cluster, management cluster and the local registry.
source "$(dirname "$0")/lib.sh"
need kind docker

if kind get clusters 2>/dev/null | grep -qx capi-mgmt; then
  log "Deleting workload cluster capi-checkout"
  mgmt delete cluster capi-checkout --wait=true --timeout=300s 2>/dev/null || true
  log "Deleting kind cluster capi-mgmt"
  kind delete cluster --name capi-mgmt
fi
# CAPD containers left behind (e.g. when the management cluster was deleted first)
docker ps -aq --filter label=io.x-k8s.kind.cluster=capi-checkout | xargs -r docker rm -f >/dev/null
docker rm -f kind-registry >/dev/null 2>&1 || true
rm -f "$WL_KUBECONFIG"
echo "Lab removed."
