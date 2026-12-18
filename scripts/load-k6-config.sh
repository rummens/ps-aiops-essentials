#!/usr/bin/env bash
# (Re)creates the two ConfigMaps every k6 Job in the management cluster mounts:
#   k6-scripts  the k6 scripts plus load/profile.yaml converted to JSON
#   k6-target   the checkout-api URL, via the workload control plane's NodePort
# Run it again after you change load/*.js or load/profile.yaml.
source "$(dirname "$0")/../setup/lib.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
python3 -c 'import json, sys, yaml; json.dump(yaml.safe_load(open(sys.argv[1])), open(sys.argv[2], "w"), indent=2)' \
  "$REPO_ROOT/load/profile.yaml" "$tmp/profile.json"

mgmt create configmap k6-scripts \
  --from-file="$REPO_ROOT/load/day.js" \
  --from-file="$REPO_ROOT/load/ramp.js" \
  --from-file="$REPO_ROOT/load/constant.js" \
  --from-file="$tmp/profile.json" \
  --dry-run=client -o yaml | mgmt apply -f -

# The control plane node never scales away, so its NodePort is a stable target.
# k6 runs in the management cluster, on the same Docker network as the CAPD nodes,
# so it never competes with checkout-api for worker capacity.
cp_ip=$(wl get nodes -l node-role.kubernetes.io/control-plane \
  -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
mgmt create configmap k6-target \
  --from-literal=TARGET_URL="http://${cp_ip}:30080/checkout" \
  --dry-run=client -o yaml | mgmt apply -f -
echo "k6 target: http://${cp_ip}:30080/checkout"
