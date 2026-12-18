#!/usr/bin/env bash
# Creates the workload cluster capi-checkout (1 control plane, 2 workers) on CAPD,
# writes its kubeconfig to ./capi-checkout.kubeconfig and installs Calico.
source "$(dirname "$0")/lib.sh"
need docker kubectl clusterctl

# Every CAPD worker would otherwise report the whole Docker host as allocatable.
# Reserve the difference, so each worker offers about 2 CPU and 4 GiB.
host_cpus=$(docker info --format '{{.NCPU}}')
host_mem_gib=$(( $(docker info --format '{{.MemTotal}}') / 1024 / 1024 / 1024 ))
reserve_cpu=$(( host_cpus > 2 ? host_cpus - 2 : 0 ))
reserve_mem=$(( host_mem_gib > 4 ? host_mem_gib - 4 : 0 ))
log "Docker host: ${host_cpus} CPU / ${host_mem_gib} GiB -> reserving cpu=${reserve_cpu}, memory=${reserve_mem}Gi per worker"
if (( host_cpus < 6 || host_mem_gib < 12 )); then
  echo "WARNING: the full lab wants at least 6 CPU and 12 GiB for Docker. Expect slow node joins." >&2
fi

sed "s#__WORKER_SYSTEM_RESERVED__#cpu=${reserve_cpu},memory=${reserve_mem}Gi#" \
  "${CLUSTER_MANIFEST:-$MANIFESTS/capi-checkout.yaml}" > "$SETUP_DIR/.capi-checkout.rendered.yaml"
# The provider webhooks can take a moment after clusterctl init returns - retry.
for attempt in 1 2 3 4 5 6; do
  mgmt apply -f "$SETUP_DIR/.capi-checkout.rendered.yaml" && break
  [ "$attempt" = 6 ] && exit 1
  echo "webhooks not ready yet, retrying in 20s"; sleep 20
done

log "Waiting for the control plane to come up (a few minutes on CAPD)"
wait_for "capi-checkout control plane initialized" 900 \
  bash -c "kubectl --kubeconfig $MGMT_KUBECONFIG --context $MGMT_CTX get cluster capi-checkout -o jsonpath='{.status.initialization.controlPlaneInitialized}' | grep -q true"

log "Writing $WL_KUBECONFIG"
clusterctl get kubeconfig capi-checkout --kubeconfig "$MGMT_KUBECONFIG" --kubeconfig-context "$MGMT_CTX" > "$WL_KUBECONFIG"
if [[ "$(uname -s)" == "Darwin" ]]; then
  # On macOS the container network isn't reachable from the host: use the LB's published port.
  lb_port=$(docker port capi-checkout-lb 6443/tcp | head -1 | sed 's/.*://')
  sed -i '' -e "s#server: https://.*#server: https://127.0.0.1:${lb_port}#" "$WL_KUBECONFIG"
fi
chmod 600 "$WL_KUBECONFIG"

log "Installing Calico $CALICO_VERSION"
wl apply -f "https://raw.githubusercontent.com/projectcalico/calico/$CALICO_VERSION/manifests/calico.yaml" >/dev/null

# All CAPD nodes share one Docker network, so plain routing is enough. Turning off
# IPIP encapsulation removes the dependency on the ipip kernel module.
wait_for "Calico default IPPool" 300 \
  bash -c "kubectl --kubeconfig $WL_KUBECONFIG get ippools.crd.projectcalico.org default-ipv4-ippool"
wl patch ippools.crd.projectcalico.org default-ipv4-ippool --type merge \
  -p '{"spec":{"ipipMode":"Never","vxlanMode":"Never"}}'

log "Waiting for 3 Ready nodes"
wait_for "3 Ready nodes" 900 \
  bash -c "[ \$(kubectl --kubeconfig $WL_KUBECONFIG get nodes --no-headers 2>/dev/null | grep -cw Ready) -ge 3 ]"

wl get nodes -L node.cluster.x-k8s.io/pool
mgmt get cluster,machinedeployment
