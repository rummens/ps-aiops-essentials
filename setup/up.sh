#!/usr/bin/env bash
# Builds the lab up to the starting point of a module.
#   ./setup/up.sh m1     kind + Cluster API, capi-checkout, reactive scaling, checkout-api, background load
#   ./setup/up.sh m2     + monitoring stack (no scrape jobs yet)
#   ./setup/up.sh m3     + module 2 scrape jobs, ServiceMonitors for kube-state-metrics and checkout-api
#   ./setup/up.sh m4     + module 3 relabeling and recording rules       (then: scripts/reset-history.sh)
#   ./setup/up.sh m5     same as m4                                       (forecaster: see m5/README.md)
#   ./setup/up.sh m6     same as m4
#   ./setup/up.sh m7     + Alertmanager, receiver identities and image
#   ./setup/up.sh m8     same as m7
#   ./setup/up.sh m9     + KEDA
# Every step is safe to run again.
source "$(dirname "$0")/lib.sh"
target=${1:-m1}
n=${target#m}
[[ "$n" =~ ^[1-9]$ ]] || { echo "usage: $0 m1..m9" >&2; exit 1; }

"$SETUP_DIR/00-local-registry.sh"
"$SETUP_DIR/01-management-cluster.sh"
[ -f "$WL_KUBECONFIG" ] && wl get nodes >/dev/null 2>&1 || "$SETUP_DIR/02-workload-cluster.sh"
"$SETUP_DIR/03-reactive-scaling.sh"
"$SETUP_DIR/04-checkout-api.sh"
(( n >= 2 )) && "$SETUP_DIR/10-monitoring.sh"
(( n >= 3 )) && "$SETUP_DIR/20-scaling-signals.sh"
if (( n >= 4 )); then
  log "Module 3 end state: relabeling and recording rules"
  wl apply -f "$REPO_ROOT/m3/node-exporter-servicemonitor.yaml" \
           -f "$REPO_ROOT/m3/kubelet-cadvisor-scrapeconfig.yaml" \
           -f "$REPO_ROOT/m3/scaling-signals-prometheusrule.yaml"
fi
if (( n >= 5 )); then
  wl -n monitoring create configmap forecaster-config --from-file="$REPO_ROOT/capacity.yaml" \
    --dry-run=client -o yaml | wl apply -f - >/dev/null
fi
(( n >= 7 )) && "$SETUP_DIR/30-alerting.sh"
(( n >= 9 )) && "$SETUP_DIR/40-keda.sh"

log "Lab ready for module $n"
echo "In every terminal:  export KUBECONFIG=$WL_KUBECONFIG:\$HOME/.kube/config"
(( n >= 4 )) && echo "History:            ./scripts/reset-history.sh   (28 days of generated history, ending now)"
exit 0
