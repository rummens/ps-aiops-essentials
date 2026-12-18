#!/usr/bin/env bash
# Starting point for the relabeling and recording-rule demos: the 2 scrape jobs from
# module 2 in their good state, plus ServiceMonitors for kube-state-metrics and
# checkout-api (http_requests_total).
source "$(dirname "$0")/lib.sh"
need kubectl

log "Scrape jobs (module 2 end state) and lab ServiceMonitors"
wl apply -f "$REPO_ROOT/m2/node-exporter-servicemonitor.yaml"
wl apply -f "$REPO_ROOT/m2/kubelet-cadvisor-scrapeconfig.yaml"
wl apply -f "$MANIFESTS/monitoring/servicemonitors-lab.yaml"
wl get nodes -L node.cluster.x-k8s.io/pool
