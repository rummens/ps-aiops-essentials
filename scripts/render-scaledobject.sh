#!/usr/bin/env bash
# Writes m9/checkout-scaledobject.yaml from the template, with the per-replica
# capacity and the 15-minute headroom from capacity.yaml - the same numbers the
# forecaster sizes replicas with.
source "$(dirname "$0")/../setup/lib.sh"
read -r rpr head15 < <(python3 -c '
import yaml; c = yaml.safe_load(open("'"$REPO_ROOT"'/capacity.yaml"))
print(c["rps_per_replica"], c.get("headroom_rps", {}).get(15, 0))')
sed -e "s/__RPS_PER_REPLICA__/$rpr/" -e "s/__HEADROOM_15M__/$head15/" \
  "$REPO_ROOT/m9/checkout-scaledobject.template.yaml" > "$REPO_ROOT/m9/checkout-scaledobject.yaml"
echo "m9/checkout-scaledobject.yaml: threshold $rpr rps per replica, headroom $head15 rps"
