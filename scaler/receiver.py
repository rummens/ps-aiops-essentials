"""Alertmanager webhook receiver that turns scaling alerts into scale requests.

One endpoint, POST /alerts. For every alert in the notification it reads the
target from the labels (target_kind, target_namespace, target_name) and the
desired size from the "desired" annotation, then:
  firing    raise only: max(current, desired), clamped to the bounds
  resolved  release to a baseline: the HPA floor goes back to 2, a
            MachineDeployment is left alone (Cluster Autoscaler scales it down)
With DRY_RUN=true (the default) it only logs what it would do.

Targets:
  HorizontalPodAutoscaler  spec.minReplicas, in this (workload) cluster
  MachineDeployment        the scale subresource, in the management cluster,
                           through the kubeconfig in MGMT_KUBECONFIG
"""
import logging
import math
import os

from flask import Flask, request
from kubernetes import client, config
from prometheus_client import Counter, make_wsgi_app
from werkzeug.middleware.dispatcher import DispatcherMiddleware

DRY_RUN = os.getenv("DRY_RUN", "true") == "true"
HPA_BASELINE = int(os.getenv("HPA_BASELINE", "2"))
MGMT_KUBECONFIG = os.getenv("MGMT_KUBECONFIG", "/etc/capi-mgmt/value")
CA_MIN = "cluster.x-k8s.io/cluster-api-autoscaler-node-group-min-size"
CA_MAX = "cluster.x-k8s.io/cluster-api-autoscaler-node-group-max-size"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("werkzeug").setLevel(logging.WARNING)   # no per-request lines in the log
ACTIONS = Counter("scaler_actions_total", "Scale writes and dry-run decisions", ["kind", "result"])

config.load_incluster_config()
hpa_api = client.AutoscalingV2Api()
mgmt_api = client.CustomObjectsApi(config.new_client_from_config(config_file=MGMT_KUBECONFIG))
MD = dict(group="cluster.x-k8s.io", version="v1beta2", plural="machinedeployments")

app = Flask(__name__)
app.wsgi_app = DispatcherMiddleware(app.wsgi_app, {"/metrics": make_wsgi_app()})


@app.post("/alerts")
def alerts():
    for a in request.get_json()["alerts"]:
        l, ann = a["labels"], a.get("annotations", {})
        if "target_kind" not in l or "desired" not in ann:
            logging.warning("rejecting alert without target: %s", a.get("fingerprint")); continue
        desired = math.ceil(float(ann["desired"]))
        try:
            handle(l["target_kind"], l["target_namespace"], l["target_name"],
                   desired, firing=(a["status"] == "firing"), fp=a.get("fingerprint"))
        except Exception:
            logging.exception("could not handle alert %s", a.get("fingerprint"))
            ACTIONS.labels(l["target_kind"], "error").inc()
    return "", 204


def handle(kind, ns, name, desired, firing, fp):
    current, lo, hi = read_current(kind, ns, name)       # replicas or minReplicas, plus bounds
    if firing:
        target = min(hi, max(current, desired))
    else:
        target = baseline_for(kind, ns, name, current)   # HPA: back to 2; MachineDeployment: leave as is
    verb = "DRY-RUN would set" if DRY_RUN else "setting"
    logging.info("%s %s %s/%s %d -> %d (alert %s, %s)", verb, kind, ns, name,
                 current, target, fp, "firing" if firing else "resolved")
    if not DRY_RUN and target != current:
        write(kind, ns, name, target)
        ACTIONS.labels(kind, "write").inc()
    else:
        ACTIONS.labels(kind, "dry_run" if DRY_RUN else "no_change").inc()


def read_current(kind, ns, name):
    if kind == "HorizontalPodAutoscaler":
        hpa = hpa_api.read_namespaced_horizontal_pod_autoscaler(name, ns)
        return hpa.spec.min_replicas, HPA_BASELINE, hpa.spec.max_replicas
    if kind == "MachineDeployment":
        md = mgmt_api.get_namespaced_custom_object(namespace=ns, name=name, **MD)
        ann = md["metadata"].get("annotations", {})
        scale = mgmt_api.get_namespaced_custom_object_scale(namespace=ns, name=name, **MD)
        return scale["spec"]["replicas"], int(ann[CA_MIN]), int(ann[CA_MAX])
    raise ValueError(f"unsupported target kind {kind}")


def baseline_for(kind, ns, name, current):
    return HPA_BASELINE if kind == "HorizontalPodAutoscaler" else current


def write(kind, ns, name, target):
    if kind == "HorizontalPodAutoscaler":
        hpa_api.patch_namespaced_horizontal_pod_autoscaler(name, ns, {"spec": {"minReplicas": target}})
    else:
        mgmt_api.patch_namespaced_custom_object_scale(namespace=ns, name=name,
                                                       body={"spec": {"replicas": target}}, **MD)


if __name__ == "__main__":
    logging.info("scaler receiver starting, DRY_RUN=%s", DRY_RUN)
    app.run(host="0.0.0.0", port=8080)
