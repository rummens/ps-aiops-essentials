#!/usr/bin/env bash
# Reactive scaling: metrics-server in the workload cluster (for HPA) and
# Cluster Autoscaler in the management cluster (for the MachineDeployment).
source "$(dirname "$0")/lib.sh"
need kubectl

log "metrics-server (workload cluster)"
wl apply -f "$MANIFESTS/metrics-server.yaml" >/dev/null
wl -n kube-system rollout status deploy/metrics-server --timeout=300s

log "Cluster Autoscaler (management cluster)"
# Cluster API already stores an admin kubeconfig for the workload cluster in the
# management cluster. Its server address works from inside the kind network, so
# Cluster Autoscaler can use it as-is.
mgmt -n default get secret capi-checkout-kubeconfig -o jsonpath='{.data.value}' \
  | base64 -d > "$SETUP_DIR/.workload-kubeconfig-incluster"
mgmt -n kube-system create secret generic capi-checkout-workload-kubeconfig \
  --from-file=value="$SETUP_DIR/.workload-kubeconfig-incluster" \
  --dry-run=client -o yaml | mgmt apply -f - >/dev/null
rm -f "$SETUP_DIR/.workload-kubeconfig-incluster"

mgmt apply -f "$MANIFESTS/cluster-autoscaler.yaml" >/dev/null
mgmt -n kube-system rollout status deploy/cluster-autoscaler --timeout=300s

echo "Cluster Autoscaler runs with upstream timing. For quick re-takes: scripts/ca-profile.sh fast"
