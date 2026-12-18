#!/usr/bin/env bash
# Re-extracts the dataset, retrains the 3 models, rebuilds the forecaster image
# and restarts the forecaster. Called by reset-history.sh --retrain.
# Needs the venv (python packages) and Docker.
source "$(dirname "$0")/../setup/lib.sh"
cd "$REPO_ROOT"

pf_pid=""
if ! curl -s --max-time 2 http://localhost:9090/-/ready >/dev/null; then
  wl -n monitoring port-forward svc/prometheus-operated 9090 >/dev/null 2>&1 &
  pf_pid=$!
  trap '[ -n "$pf_pid" ] && kill $pf_pid 2>/dev/null' EXIT
  wait_for "Prometheus port-forward" 60 curl -s --max-time 2 http://localhost:9090/-/ready
fi
# Prometheus answers before the first rule evaluations have caught up - give it a minute.
sleep 60

python3 m4/extract.py
python3 m4/clean.py
python3 m5/baseline_predict_linear.py
python3 m5/train_horizons.py

if wl -n monitoring get deploy forecaster >/dev/null 2>&1; then
  log "Rebuilding and restarting the forecaster"
  docker build -q -f forecaster/Dockerfile -t localhost:5001/forecaster:0.1 .
  docker push -q localhost:5001/forecaster:0.1
  wl -n monitoring create configmap forecaster-config --from-file=capacity.yaml \
    --dry-run=client -o yaml | wl apply -f - >/dev/null
  wl -n monitoring rollout restart deploy/forecaster
  wl -n monitoring rollout status deploy/forecaster --timeout=180s
fi
