#!/usr/bin/env bash
# Deploys checkout-api (Deployment, NodePort Service, HPA) to the workload cluster,
# loads the k6 scripts into the management cluster and starts the background traffic.
source "$(dirname "$0")/lib.sh"
need kubectl python3

log "checkout-api (workload cluster)"
wl apply -f "$MANIFESTS/checkout-api.yaml"
wl -n checkout rollout status deploy/checkout-api --timeout=300s

log "k6 scripts and target (management cluster)"
"$REPO_ROOT/scripts/load-k6-config.sh"

log "Background traffic"
if mgmt get job k6-background >/dev/null 2>&1; then
  echo "k6-background already running"
else
  mgmt apply -f "$REPO_ROOT/load/k6-background-job.yaml"
fi
