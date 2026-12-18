#!/usr/bin/env bash
# Replaces Prometheus' data with 4 weeks of generated history that ends now.
#
#   ./scripts/reset-history.sh [--ramp-at HH:MM] [--retrain]
#
# 1. generates the history from load/profile.yaml (scripts/gen_history.py)
# 2. scales Prometheus to 0 and wipes its TSDB
# 3. writes the history as TSDB blocks into the Prometheus volume (promtool)
# 4. scales Prometheus back to 1 - live recording rules continue the history
# 5. --retrain: re-extracts the dataset, retrains the models and redeploys the forecaster
#
# Run it on a weekday, 60-75 minutes before a live ramp at --ramp-at: the
# calendar features know the day, and the forecaster needs fresh history.
# Everything Prometheus stored before is gone afterwards - comparison runs
# keep their numbers in runs/, never in Prometheus.
source "$(dirname "$0")/../setup/lib.sh"
need kubectl python3

RAMP_AT="" RETRAIN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --ramp-at) RAMP_AT=$2; shift 2 ;;
    --retrain) RETRAIN=1; shift ;;
    *) echo "usage: $0 [--ramp-at HH:MM] [--retrain]" >&2; exit 1 ;;
  esac
done

NODE_JOIN_MINUTES=${NODE_JOIN_MINUTES:-2}   # set it to what you measured in the baseline run
work="$REPO_ROOT/.history"
mkdir -p "$work"

workers=$(wl get nodes -l node.cluster.x-k8s.io/pool=workers -o name | sed 's#node/##' | sort | head -2 | paste -sd, -)
cp_node=$(wl get nodes -l node.cluster.x-k8s.io/pool=control-plane -o name | sed 's#node/##' | head -1)

log "Generating 28 days of history (ramp ${RAMP_AT:-from profile.yaml}, node join ${NODE_JOIN_MINUTES} min)"
python3 "$REPO_ROOT/scripts/gen_history.py" --profile "$REPO_ROOT/load/profile.yaml" \
  --out "$work/history.om" --events "$work/events.json" --workers "$workers" --control-plane "$cp_node" \
  --node-join-minutes "$NODE_JOIN_MINUTES" ${RAMP_AT:+--ramp-at "$RAMP_AT"}
if [ -n "$RAMP_AT" ]; then echo "$RAMP_AT" > "$work/ramp-at"; fi

log "Stopping Prometheus"
wl -n monitoring patch prometheus scaling --type merge -p '{"spec":{"replicas":0}}' >/dev/null
wl -n monitoring wait --for=delete pod/prometheus-scaling-0 --timeout=180s 2>/dev/null || true

log "Writing TSDB blocks into the Prometheus volume"
wl -n monitoring delete pod history-loader --ignore-not-found >/dev/null
wl apply -f - >/dev/null <<'EOF'
apiVersion: v1
kind: Pod
metadata:
  name: history-loader
  namespace: monitoring
spec:
  restartPolicy: Never
  securityContext:
    runAsNonRoot: true
    runAsUser: 1000
    fsGroup: 2000
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: loader
      image: quay.io/prometheus/prometheus:v3.13.5
      command: ["sleep", "3600"]
      securityContext:
        allowPrivilegeEscalation: false
        capabilities:
          drop: ["ALL"]
      volumeMounts:
        - name: db
          mountPath: /prometheus
          subPath: prometheus-db      # the operator mounts the same sub path
  volumes:
    - name: db
      persistentVolumeClaim:
        claimName: prometheus-scaling-db-prometheus-scaling-0
EOF
wl -n monitoring wait --for=condition=Ready pod/history-loader --timeout=180s >/dev/null
wl -n monitoring cp "$work/history.om" history-loader:/tmp/history.om
wl -n monitoring exec history-loader -- sh -c \
  'rm -rf /prometheus/* && promtool tsdb create-blocks-from openmetrics --max-block-duration=24h /tmp/history.om /prometheus >/dev/null && ls /prometheus | wc -l'
wl -n monitoring delete pod history-loader --wait=false >/dev/null

log "Starting Prometheus"
wl -n monitoring patch prometheus scaling --type merge -p '{"spec":{"replicas":1}}' >/dev/null
wait_for "prometheus-scaling-0 Ready" 300 \
  bash -c "kubectl --kubeconfig $WL_KUBECONFIG -n monitoring get pod prometheus-scaling-0 -o jsonpath='{.status.containerStatuses[*].ready}' | grep -qv false"
rm -f "$work/history.om"
echo "Prometheus is back with 28 days of history."

if [ "$RETRAIN" = 1 ]; then
  log "Retraining (extract -> clean -> train -> forecaster)"
  "$REPO_ROOT/scripts/retrain.sh"
fi
