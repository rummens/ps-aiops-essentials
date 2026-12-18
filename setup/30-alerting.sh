#!/usr/bin/env bash
# Alerting plumbing for the scaling-alert demos:
#  - Alertmanager "scaling" and Prometheus "scaling" pointed at it
#  - ServiceAccount "scaler" that may patch the checkout-api HPA (workload cluster)
#  - ServiceAccount "capi-scaler" that may scale capi-checkout-md-0 (management cluster),
#    handed to the receiver as the Secret capi-mgmt-kubeconfig
#  - the receiver image localhost:5001/scaler:0.1
source "$(dirname "$0")/lib.sh"
need kubectl docker

log "Alertmanager and the scaler ServiceAccount (workload cluster)"
wl apply -f "$MANIFESTS/monitoring/alertmanager.yaml"
wl -n monitoring patch prometheus scaling --type merge -p \
  '{"spec":{"alerting":{"alertmanagers":[{"namespace":"monitoring","name":"alertmanager-operated","port":"web"}]}}}'

log "capi-scaler identity (management cluster)"
mgmt apply -f "$MANIFESTS/capi-scaler-rbac.yaml"
wait_for "capi-scaler token" 60 bash -c \
  "kubectl --kubeconfig $MGMT_KUBECONFIG --context $MGMT_CTX -n default get secret capi-scaler-token -o jsonpath='{.data.token}' | grep -q ."
token=$(mgmt -n default get secret capi-scaler-token -o jsonpath='{.data.token}' | base64 -d)
ca=$(mgmt -n default get secret capi-scaler-token -o jsonpath='{.data.ca\.crt}')
# The receiver runs in the workload cluster and reaches the management API server
# over the kind Docker network.
mgmt_ip=$(docker inspect -f '{{.NetworkSettings.Networks.kind.IPAddress}}' capi-mgmt-control-plane)
cat > "$SETUP_DIR/.capi-mgmt-kubeconfig" <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: capi-mgmt
    cluster:
      server: https://${mgmt_ip}:6443
      certificate-authority-data: ${ca}
users:
  - name: capi-scaler
    user:
      token: ${token}
contexts:
  - name: capi-scaler@capi-mgmt
    context: {cluster: capi-mgmt, user: capi-scaler, namespace: default}
current-context: capi-scaler@capi-mgmt
EOF
wl -n monitoring create secret generic capi-mgmt-kubeconfig \
  --from-file=value="$SETUP_DIR/.capi-mgmt-kubeconfig" --dry-run=client -o yaml | wl apply -f - >/dev/null
rm -f "$SETUP_DIR/.capi-mgmt-kubeconfig"

log "Receiver image localhost:5001/scaler:0.1"
docker build -q -t localhost:5001/scaler:0.1 "$REPO_ROOT/scaler"
docker push -q localhost:5001/scaler:0.1

wl -n monitoring rollout status statefulset/alertmanager-scaling --timeout=300s
echo
echo "Alertmanager UI: kubectl -n monitoring port-forward svc/alertmanager-operated 9093  ->  http://localhost:9093"
