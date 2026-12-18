#!/usr/bin/env bash
# Monitoring stack in the workload cluster, installed as a black box:
# local-path storage, Prometheus Operator, Prometheus "scaling", Node Exporter,
# kube-state-metrics, and a token for kubelet (cAdvisor) scrapes.
# No ServiceMonitor or ScrapeConfig yet - wiring those up is the first demo of module 2.
source "$(dirname "$0")/lib.sh"
need kubectl

PROM_OPERATOR_VERSION="v0.96.0"
LOCAL_PATH_VERSION="v0.0.37"
M="$MANIFESTS/monitoring"

log "local-path storage provisioner $LOCAL_PATH_VERSION"
wl apply -f "https://raw.githubusercontent.com/rancher/local-path-provisioner/$LOCAL_PATH_VERSION/deploy/local-path-storage.yaml" >/dev/null
# Its helper pods mount hostPath, which the cluster-wide "baseline" Pod Security level blocks.
wl label namespace local-path-storage pod-security.kubernetes.io/enforce=privileged pod-security.kubernetes.io/warn=privileged --overwrite >/dev/null

log "Prometheus Operator $PROM_OPERATOR_VERSION"
# The CRDs are too big for client-side apply - server-side is required.
wl apply --server-side --force-conflicts \
  -f "https://github.com/prometheus-operator/prometheus-operator/releases/download/$PROM_OPERATOR_VERSION/bundle.yaml" >/dev/null
wl -n default rollout status deploy/prometheus-operator --timeout=300s

log "Prometheus, Node Exporter, kube-state-metrics"
wl apply -f "$M/00-namespace.yaml"
wl apply -f "$M/kubelet-scraper.yaml" -f "$M/node-exporter.yaml" -f "$M/kube-state-metrics.yaml"
wait_for "Prometheus CRD" 120 bash -c "kubectl --kubeconfig $WL_KUBECONFIG get crd prometheuses.monitoring.coreos.com"
wl apply -f "$M/prometheus.yaml"
wait_for "prometheus-scaling-0 running" 600 \
  bash -c "kubectl --kubeconfig $WL_KUBECONFIG -n monitoring get pod prometheus-scaling-0 -o jsonpath='{.status.containerStatuses[*].ready}' | grep -qv false"
wl -n monitoring get pods
echo
echo "Prometheus UI: kubectl -n monitoring port-forward svc/prometheus-operated 9090  ->  http://localhost:9090"
