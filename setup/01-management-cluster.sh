#!/usr/bin/env bash
# Creates the kind management cluster capi-mgmt and installs Cluster API with the
# Docker provider (CAPD). The repo's runs/ folder is mounted into the kind node, so
# k6 Jobs running in this cluster write their results straight into runs/.
source "$(dirname "$0")/lib.sh"
need docker kind kubectl clusterctl

mkdir -p "$REPO_ROOT/runs"

if kind get clusters 2>/dev/null | grep -qx capi-mgmt; then
  log "kind cluster capi-mgmt already exists, skipping create"
else
  log "Creating kind cluster capi-mgmt"
  sed -e "s#__KIND_NODE_IMAGE__#$KIND_NODE_IMAGE#" -e "s#__RUNS_DIR__#$REPO_ROOT/runs#" \
    "$SETUP_DIR/kind-capi-mgmt.yaml" > "$SETUP_DIR/.kind-capi-mgmt.rendered.yaml"
  kind create cluster --config "$SETUP_DIR/.kind-capi-mgmt.rendered.yaml"
fi

log "Installing Cluster API $CAPI_VERSION (core, kubeadm, docker)"
if mgmt get deploy -n capi-system capi-controller-manager >/dev/null 2>&1; then
  echo "Cluster API already installed"
else
  CLUSTER_TOPOLOGY=true clusterctl init --kubeconfig "$MGMT_KUBECONFIG" --kubeconfig-context "$MGMT_CTX" \
    --core "cluster-api:$CAPI_VERSION" \
    --bootstrap "kubeadm:$CAPI_VERSION" \
    --control-plane "kubeadm:$CAPI_VERSION" \
    --infrastructure "docker:$CAPI_VERSION" \
    --wait-providers
fi

for d in capi-system/capi-controller-manager \
         capi-kubeadm-bootstrap-system/capi-kubeadm-bootstrap-controller-manager \
         capi-kubeadm-control-plane-system/capi-kubeadm-control-plane-controller-manager \
         capd-system/capd-controller-manager; do
  mgmt -n "${d%%/*}" rollout status deploy/"${d##*/}" --timeout=300s
done
mgmt get providers -A
