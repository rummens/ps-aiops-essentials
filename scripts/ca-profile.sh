#!/usr/bin/env bash
# Switches Cluster Autoscaler's scale-down timing. Restarts the autoscaler.
#   default     upstream timing (10m unneeded, 10m delay after add) - what the baseline shows
#   fast        1m / 1m - for quick re-takes and resets between runs
#   comparison  20m unneeded - used for the predictive vs reactive comparison runs
source "$(dirname "$0")/../setup/lib.sh"

base='"--cloud-provider=clusterapi","--kubeconfig=/etc/kubernetes/workload/value","--clusterapi-cloud-config-authoritative","--node-group-auto-discovery=clusterapi:clusterName=capi-checkout","--v=2"'
case "${1:-}" in
  default)    extra='' ;;
  fast)       extra=',"--scale-down-unneeded-time=1m","--scale-down-delay-after-add=1m"' ;;
  comparison) extra=',"--scale-down-unneeded-time=20m"' ;;
  *) echo "usage: $0 default|fast|comparison" >&2; exit 1 ;;
esac

mgmt -n kube-system patch deploy cluster-autoscaler --type json \
  -p "[{\"op\":\"replace\",\"path\":\"/spec/template/spec/containers/0/args\",\"value\":[${base}${extra}]}]"
mgmt -n kube-system rollout status deploy/cluster-autoscaler --timeout=180s
