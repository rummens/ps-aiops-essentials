#!/usr/bin/env bash
# Runs the capacity sweep (about 2 hours). Needs the Prometheus port-forward on
# localhost:9090 and the venv. See scripts/capacity_sweep.py for the details.
source "$(dirname "$0")/../setup/lib.sh"
cd "$REPO_ROOT"
python3 scripts/capacity_sweep.py "$@"
