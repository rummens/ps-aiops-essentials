"""The capacity model: forecast traffic -> replicas -> worker nodes.

    python m5/capacity.py     # fits the sweep, writes rps_per_replica into capacity.yaml,
                              # and prints replicas and nodes for 2 forecast values

The forecaster imports refresh_capacity(), replicas_for() and nodes_for().
"""
import math
import os
import sys

import joblib
import pandas as pd
import requests
import yaml
from sklearn.linear_model import LinearRegression

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PROM = os.getenv("PROM_URL", "http://localhost:9090")
CAPACITY_YAML = os.getenv("CAPACITY_YAML", "capacity.yaml")

CFG = yaml.safe_load(open(CAPACITY_YAML))
CPU_REQ, MEM_REQ = CFG["cpu_request"], CFG["mem_request_bytes"]
CPU_TARGET, MEM_TARGET = CFG["cpu_target"], CFG["mem_target"]
rps_per_replica = CFG.get("rps_per_replica")
pods_per_node = None


def instant(query):
    """Instant query -> {resource: value} (or {"": value} without a resource label)."""
    r = requests.get(f"{PROM}/api/v1/query", params={"query": query}, timeout=10)
    r.raise_for_status()
    return {s["metric"].get("resource", ""): float(s["value"][1]) for s in r.json()["data"]["result"]}


def instant_scalar(query):
    return next(iter(instant(query).values()))


def fit_sweep(path="data/capacity_sweep.parquet"):
    """CPU and memory per replica against traffic per replica, from the load-test sweep."""
    global rps_per_replica
    sweep = pd.read_parquet(path)
    sweep["rps_per_replica"] = sweep["http_rps"] / sweep["replicas"]
    sweep["cpu_per_replica"] = sweep["cpu_cores"] / sweep["replicas"]
    sweep["mem_per_replica"] = sweep["mem_bytes"] / sweep["replicas"]

    cpu_m = LinearRegression().fit(sweep[["rps_per_replica"]], sweep["cpu_per_replica"])
    mem_m = LinearRegression().fit(sweep[["rps_per_replica"]], sweep["mem_per_replica"])
    print("CPU: base", round(cpu_m.intercept_, 4), "cores, per rps", round(cpu_m.coef_[0], 5))
    print("MEM: base", round(mem_m.intercept_ / 2**20, 1), "MiB, per rps", round(mem_m.coef_[0] / 2**20, 3))

    # The same target the HPA uses, so the forecast and the HPA agree on what "full" means.
    max_rps_cpu = (CPU_TARGET * CPU_REQ - cpu_m.intercept_) / cpu_m.coef_[0]
    if mem_m.coef_[0] > 0:
        max_rps_mem = (MEM_TARGET * MEM_REQ - mem_m.intercept_) / mem_m.coef_[0]
    else:
        max_rps_mem = float("inf")  # memory doesn't grow with traffic
    rps_per_replica = min(max_rps_cpu, max_rps_mem)
    print(f"one replica: {rps_per_replica:.0f} rps (cpu {max_rps_cpu:.0f}, mem {max_rps_mem:.0f})")
    return rps_per_replica


def replicas_for(rps, min_replicas=CFG["min_replicas"]):
    return max(min_replicas, math.ceil(rps / rps_per_replica))


def refresh_capacity():
    """Pods per worker, from the recorded pool signals. The forecaster calls this every run."""
    global pods_per_node
    pool = CFG["nodepool"]
    alloc = instant(f'nodepool:kube_node_status_allocatable:sum{{nodepool="{pool}"}}')
    reqs = instant(f'nodepool:kube_pod_container_resource_requests:sum{{nodepool="{pool}"}}')
    mine = instant('sum by (resource) (kube_pod_container_resource_requests{namespace="checkout"})')
    workers = instant_scalar(f'count(node:nodepool:info{{nodepool="{pool}"}})')
    free_cpu = (alloc["cpu"] - (reqs["cpu"] - mine["cpu"])) / workers       # per worker
    free_mem = (alloc["memory"] - (reqs["memory"] - mine["memory"])) / workers
    pods_per_node = max(1, int(min(free_cpu // CPU_REQ, free_mem // MEM_REQ)))
    return pods_per_node


def nodes_for(replicas, lo=CFG["min_nodes"], hi=CFG["max_nodes"]):
    return min(hi, max(lo, math.ceil(replicas / pods_per_node)))


def main():
    fit_sweep()
    CFG["rps_per_replica"] = round(float(rps_per_replica), 1)
    yaml.safe_dump(CFG, open(CAPACITY_YAML, "w"), sort_keys=False)
    print(f"wrote rps_per_replica={CFG['rps_per_replica']} to {CAPACITY_YAML}")

    print("pods per worker:", refresh_capacity())

    # the 30-minute forecast right now, and at the peak of the last weekday ramp
    from m5.features import build_features
    y = pd.read_parquet("data/training_dataset.parquet")["http_rps"]
    b = joblib.load("models/demand_h30.joblib")
    X, _ = build_features(y, 30)
    X = X[b["columns"]].dropna()
    fc = pd.Series(b["model"].predict(X), index=X.index)
    forecast_now_30m = fc.iloc[-1]
    days = pd.unique(fc.index.date)[:-1]                     # complete days only
    last_weekday = [d for d in days if pd.Timestamp(d).dayofweek < 5][-1]
    forecast_peak_30m = fc.loc[str(last_weekday)].max()
    for rps in [forecast_now_30m, forecast_peak_30m]:
        r = replicas_for(rps)
        print(f"{rps:6.0f} rps → {r:2d} replicas → {nodes_for(r)} nodes")


if __name__ == "__main__":
    main()
