#!/usr/bin/env bash
# Timeline recorder for scaling runs.
#
# Record (runs until you stop it, or --duration seconds, default 2 h):
#   ./scripts/timeline.sh --namespace checkout --out runs/baseline-timeline.csv [--alerts] [--metrics] &
# Summarize:
#   ./scripts/timeline.sh --summary runs/baseline-timeline.csv [--k6 runs/baseline-k6.json]
#
# Every 15 s it samples worker nodes, ready/desired replicas and Pending pods, and it
# writes one event row the first time each of these happens:
#   ramp_start      a k6 ramp Job started in the management cluster
#   first_pending   the first checkout-api pod went Pending
#   scale_up        Cluster Autoscaler logged a scale-up
#   machine_running a new Machine reached Running
#   node_ready      a new worker node became Ready
#   last_pod_ready  after pods were Pending: all replicas Ready, nothing Pending
# --alerts adds alert_node_firing, alert_pod_firing (Prometheus API) and receiver_write
# (scaler log). --metrics adds request rate, pool CPU utilization and pods per node
# from Prometheus. Both need PROM (default http://localhost:9090).
#
# The CSV is the only record a run needs: later comparisons never depend on
# Prometheus history, which scripts/reset-history.sh wipes.
source "$(dirname "$0")/../setup/lib.sh"
set +e +o pipefail   # a recorder must keep going; grep -q in pipes would trip pipefail

NS=checkout OUT="" ALERTS=0 METRICS=0 DURATION=7200 SUMMARY="" K6=""
PROM=${PROM:-http://localhost:9090}
while [ $# -gt 0 ]; do
  case "$1" in
    --namespace) NS=$2; shift 2 ;;
    --out) OUT=$2; shift 2 ;;
    --alerts) ALERTS=1; shift ;;
    --metrics) METRICS=1; shift ;;
    --duration) DURATION=$2; shift 2 ;;
    --summary) SUMMARY=$2; shift 2 ;;
    --k6) K6=$2; shift 2 ;;
    *) echo "unknown option $1" >&2; exit 1 ;;
  esac
done

if [ -n "$SUMMARY" ]; then
  exec python3 "$(dirname "$0")/timeline_summary.py" "$SUMMARY" ${K6:+--k6 "$K6"}
fi
[ -n "$OUT" ] || { echo "--out is required" >&2; exit 1; }
mkdir -p "$(dirname "$OUT")"

promq() {  # instant query -> first value, empty if none
  curl -s --max-time 5 "$PROM/api/v1/query" --data-urlencode "query=$1" \
    | jq -r '.data.result[0].value[1] // empty' 2>/dev/null
}

start_iso=$(date -u +%Y-%m-%dT%H:%M:%SZ)
start_workers=$(wl get nodes -l node.cluster.x-k8s.io/pool=workers --no-headers 2>/dev/null | grep -cw Ready || true)
start_machines=$(mgmt get machines -l cluster.x-k8s.io/deployment-name=capi-checkout-md-0 \
  -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}' | grep -c Running || true)
seen=" "   # events already written (plain string: macOS ships bash 3.2)
pending_seen=0

echo "ts,event,worker_nodes,ready_replicas,spec_replicas,pending_pods,rps,pool_cpu_util,pods_per_node" > "$OUT"
echo "recording to $OUT (started $start_iso, $start_workers workers)" >&2

end=$((SECONDS + DURATION))
while [ $SECONDS -lt $end ]; do
  ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  workers=$(wl get nodes -l node.cluster.x-k8s.io/pool=workers --no-headers 2>/dev/null | grep -cw Ready || true)
  read -r ready spec < <(wl -n "$NS" get deploy checkout-api \
    -o jsonpath='{.status.readyReplicas} {.spec.replicas}' 2>/dev/null || echo "0 0")
  pending=$(wl -n "$NS" get pods -l app=checkout-api --field-selector=status.phase=Pending --no-headers 2>/dev/null | wc -l | tr -d ' ')
  rps="" util="" ppn=""
  if [ "$METRICS" = 1 ]; then
    rps=$(promq 'namespace:http_requests:rate1m{namespace="checkout"}')
    util=$(promq 'nodepool:node_cpu_utilisation:ratio{nodepool="workers"}')
    ppn=$(promq 'capacity_pods_per_node{nodepool="workers"}')
  fi
  row="${workers},${ready:-0},${spec:-0},${pending},${rps},${util},${ppn}"
  echo "${ts},,${row}" >> "$OUT"

  event() {  # write an event row once
    case "$seen" in *" $1 "*) return ;; esac
    seen="$seen$1 "
    echo "${ts},$1,${row}" >> "$OUT"
    echo "$ts  $1" >&2
  }

  if mgmt get jobs -l app=k6 -o jsonpath='{range .items[*]}{.metadata.name} {.status.startTime}{"\n"}{end}' 2>/dev/null \
      | grep -v '^k6-background' | awk -v s="$start_iso" '$2 >= s' | grep -q .; then
    event ramp_start
  fi
  if [ "$pending" -gt 0 ]; then pending_seen=1; event first_pending; fi
  if mgmt -n kube-system logs deploy/cluster-autoscaler --since-time="$start_iso" 2>/dev/null \
      | grep -q 'Scale-up: setting group'; then
    event scale_up
  fi
  machines=$(mgmt get machines -l cluster.x-k8s.io/deployment-name=capi-checkout-md-0 \
    -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}' 2>/dev/null | grep -c Running || true)
  [ "$machines" -gt "$start_machines" ] && event machine_running
  [ "$workers" -gt "$start_workers" ] && event node_ready
  if [ "$pending_seen" = 1 ] && [ "$pending" = 0 ] && [ "${ready:-0}" = "${spec:-0}" ]; then
    event last_pod_ready
  fi
  if [ "$ALERTS" = 1 ]; then
    [ -n "$(promq 'ALERTS{alertname="NodePoolForecastAboveCapacity",alertstate="firing"}')" ] && event alert_node_firing
    [ -n "$(promq 'ALERTS{alertname="CheckoutForecastAboveReplicaFloor",alertstate="firing"}')" ] && event alert_pod_firing
    if wl -n monitoring logs deploy/scaler --since-time="$start_iso" 2>/dev/null | grep -q ' setting '; then
      event receiver_write
    fi
  fi
  sleep 15
done
