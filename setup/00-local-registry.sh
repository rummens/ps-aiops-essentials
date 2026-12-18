#!/usr/bin/env bash
# Local image registry on the kind Docker network.
# You push to localhost:5001 from your machine; the CAPD nodes pull the same
# name through kind-registry:5000 (see the containerd hosts.toml in capi-checkout.yaml).
source "$(dirname "$0")/lib.sh"
need docker

docker network inspect kind >/dev/null 2>&1 || docker network create kind >/dev/null
if [ "$(docker inspect -f '{{.State.Running}}' kind-registry 2>/dev/null)" != "true" ]; then
  log "Starting kind-registry on localhost:5001"
  docker run -d --restart=always --name kind-registry --network kind \
    -p 127.0.0.1:5001:5000 registry:2 >/dev/null
else
  log "kind-registry already running"
fi
