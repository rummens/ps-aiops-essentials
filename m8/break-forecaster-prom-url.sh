#!/usr/bin/env bash
# Cuts the forecaster off from Prometheus WITHOUT restarting it: a NetworkPolicy
# that only allows DNS egress. The process keeps running and keeps serving its
# last forecast on /metrics - stale, but it looks healthy.
#   ./m8/break-forecaster-prom-url.sh            break it
#   ./m8/break-forecaster-prom-url.sh --restore  fix it
# (Changing PROM_URL with "kubectl set env" would restart the pod, and a fresh pod
#  has no last values to keep - that's the easy failure, not this one.)
source "$(dirname "$0")/../setup/lib.sh"
if [ "${1:-}" = "--restore" ]; then
  wl -n monitoring delete networkpolicy forecaster-no-prometheus --ignore-not-found
  exit 0
fi
wl apply -f - <<'YAML'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: forecaster-no-prometheus
  namespace: monitoring
spec:
  podSelector:
    matchLabels:
      app: forecaster
  policyTypes: [Egress]
  egress:
    - ports:
        - {protocol: UDP, port: 53}
        - {protocol: TCP, port: 53}
YAML
