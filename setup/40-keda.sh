#!/usr/bin/env bash
# KEDA in namespace "keda" (workload cluster), installed as a black box.
source "$(dirname "$0")/lib.sh"
need kubectl
KEDA_VERSION="2.21.2"

log "KEDA $KEDA_VERSION"
# The CRDs are large - server-side apply.
wl apply --server-side --force-conflicts \
  -f "https://github.com/kedacore/keda/releases/download/v${KEDA_VERSION}/keda-${KEDA_VERSION}.yaml" >/dev/null
wl -n keda rollout status deploy/keda-operator --timeout=300s
wl -n keda rollout status deploy/keda-metrics-apiserver --timeout=300s
wl -n keda rollout status deploy/keda-admission --timeout=300s
wl get apiservice v1beta1.external.metrics.k8s.io
