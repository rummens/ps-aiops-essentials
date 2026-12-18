"""Controlled load-test sweep for the capacity model (about 2 hours).

    ./scripts/capacity_sweep.sh [--max-rps-per-replica N] [--quick]

For 2, 4 and 6 replicas, it pins the HPA (minReplicas = maxReplicas = level),
waits until nothing is Pending, then plays 5 constant arrival rates on top of
the background traffic. Each step: 2 min warm-up + 4 min measurement. The
measured minutes go into data/capacity_sweep.parquet; the HPA is restored at
the end, even after an error.

--max-rps-per-replica: the most traffic one replica takes before its CPU gets throttled
(or reaches ~90 % of its request). Without it, a short probe at 2 replicas finds it first.
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from m4.extract import query_range  # noqa: E402

WL = ["kubectl", "--kubeconfig", str(REPO / "capi-checkout.kubeconfig")]
MGMT = ["kubectl", "--context", "kind-capi-mgmt"]
PROM = "http://localhost:9090"
SIGNALS = {
    "http_rps": 'sum(rate(http_requests_total{namespace="checkout"}[1m]))',
    "cpu_cores": 'sum(rate(container_cpu_usage_seconds_total{namespace="checkout",container="checkout-api"}[1m]))',
    "mem_bytes": 'sum(container_memory_working_set_bytes{namespace="checkout",container="checkout-api"})',
    "replicas": 'max(kube_deployment_status_replicas_available{namespace="checkout",deployment="checkout-api"})',
    "throttle_ratio": 'sum(rate(container_cpu_cfs_throttled_periods_total{namespace="checkout",container="checkout-api"}[1m]))'
                      ' / sum(rate(container_cpu_cfs_periods_total{namespace="checkout",container="checkout-api"}[1m]))',
}


def sh(cmd, **kw):
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kw).stdout


def instant(q):
    r = requests.get(f"{PROM}/api/v1/query", params={"query": q}, timeout=10).json()["data"]["result"]
    return float(r[0]["value"][1]) if r else 0.0


def pin_hpa(level):
    sh(WL + ["-n", "checkout", "patch", "hpa", "checkout-api", "--type", "merge",
             "-p", json.dumps({"spec": {"minReplicas": level, "maxReplicas": level}})])
    deadline = time.time() + 900
    while time.time() < deadline:     # Cluster Autoscaler may have to add nodes first
        out = sh(WL + ["-n", "checkout", "get", "deploy", "checkout-api",
                       "-o", "jsonpath={.status.readyReplicas} {.spec.replicas}"]).split()
        pending = sh(WL + ["-n", "checkout", "get", "pods", "--field-selector=status.phase=Pending",
                           "--no-headers"]).strip()
        if len(out) == 2 and out[0] == out[1] == str(level) and not pending:
            return
        time.sleep(10)
    raise RuntimeError(f"replicas never reached {level}")


def run_step(rate, minutes):
    job = (REPO / "load/k6-sweep-job.yaml").read_text()
    job = job.replace("__RATE__", str(int(rate))).replace("__DURATION__", f"{minutes}m")
    subprocess.run(MGMT + ["delete", "job", "k6-sweep", "--ignore-not-found", "--wait=true"],
                   check=True, capture_output=True)
    subprocess.run(MGMT + ["apply", "-f", "-"], input=job, text=True, check=True, capture_output=True)


def measure(start, end):
    with requests.Session() as s:
        data = {k: query_range(s, q, start, end) for k, q in SIGNALS.items()}
    return pd.DataFrame(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-rps-per-replica", type=float)
    ap.add_argument("--quick", action="store_true", help="1 level, 2 steps, 3 min each - to test the script")
    a = ap.parse_args()

    levels, pcts, warm, meas = [2, 4, 6], [15, 35, 55, 75, 90], 2, 4
    if a.quick:
        levels, pcts, warm, meas = [2], [35, 75], 1, 2

    orig = json.loads(sh(WL + ["-n", "checkout", "get", "hpa", "checkout-api", "-o", "json"]))["spec"]
    rows = []
    try:
        max_rps = a.max_rps_per_replica
        if not max_rps:
            print("probe: 2 replicas, stepping up until CPU throttling starts or CPU per replica reaches 90% of its request")
            pin_hpa(2)
            prev = None
            for extra in range(50, 2000, 50):
                run_step(extra, 2)
                time.sleep(110)
                cpu = instant(SIGNALS["cpu_cores"]) / 2
                rps = instant(SIGNALS["http_rps"]) / 2
                throttle = instant(SIGNALS["throttle_ratio"])
                print(f"  +{extra} rps -> {rps:.0f} rps/replica, cpu {cpu:.2f} cores/replica, throttle {throttle:.3f}")
                # the CPU limit equals the request: throttling starts well below it, and throttled
                # steps would fail the "throttle ratio < 0.05" check
                if throttle >= 0.05 and prev:
                    max_rps = prev  # the last step that wasn't throttled yet
                    break
                if cpu >= 0.9 * 0.5:
                    max_rps = rps
                    break
                prev = rps
            print(f"max rps per replica ~ {max_rps:.0f}")

        for level in levels:
            print(f"level {level} replicas")
            pin_hpa(level)
            for pct in pcts:
                # the previous step must leave the 1m rate window first, or it counts as background
                subprocess.run(MGMT + ["delete", "job", "k6-sweep", "--ignore-not-found", "--wait=true"],
                               check=True, capture_output=True)
                time.sleep(75)
                background = instant(SIGNALS["http_rps"])
                # k6-background keeps running: a step can't go below it
                target = max(level * max_rps * pct / 100, background)
                extra = max(0, target - background)
                run_step(extra, warm + meas)
                time.sleep(warm * 60)
                t0 = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
                time.sleep(meas * 60 + 30)
                df = measure(t0, t0 + timedelta(minutes=meas - 1))
                df["step_id"] = f"r{level}-p{pct}"
                df["replica_level"] = level
                df["target_rps"] = target
                rows.append(df)
                print(f"  {pct:3d}%: target {target:5.0f} rps, got {df['http_rps'].mean():5.0f}, "
                      f"cpu {df['cpu_cores'].mean():.2f}, throttle {df['throttle_ratio'].mean():.3f}")
    finally:
        sh(WL + ["-n", "checkout", "patch", "hpa", "checkout-api", "--type", "merge",
                 "-p", json.dumps({"spec": {"minReplicas": orig["minReplicas"], "maxReplicas": orig["maxReplicas"]}})])
        subprocess.run(MGMT + ["delete", "job", "k6-sweep", "--ignore-not-found"], capture_output=True)
        print("HPA restored")

    sweep = pd.concat(rows).rename_axis("ts").reset_index()
    sweep = sweep[["ts", "step_id", "replica_level", "target_rps", "http_rps", "cpu_cores",
                   "mem_bytes", "replicas", "throttle_ratio"]]
    out = REPO / "data/capacity_sweep.parquet"
    sweep.to_parquet(out)

    # acceptance checks from the course notes
    checks = {
        "replicas constant and equal to level": bool((sweep["replicas"] == sweep["replica_level"]).all()),
        "achieved rps within 5% of target": bool(
            ((sweep.groupby("step_id")["http_rps"].mean() / sweep.groupby("step_id")["target_rps"].first() - 1)
             .abs() < 0.05).all()),
        "throttle ratio < 0.05": bool((sweep["throttle_ratio"].fillna(0) < 0.05).all()),
    }
    rpr = sweep["http_rps"] / sweep["replicas"]
    cpr = sweep["cpu_cores"] / sweep["replicas"]
    r2 = rpr.corr(cpr) ** 2
    checks[f"cpu per replica linear in rps per replica (R² = {r2:.3f} > 0.9)"] = bool(r2 > 0.9)
    readme = REPO / "data/capacity_sweep.README.md"
    readme.write_text(
        "# Capacity sweep\n\n"
        f"- run: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC\n"
        f"- grid: replicas {levels}, load {pcts} % of {max_rps:.0f} rps per replica, "
        f"{warm} min warm-up + {meas} min measurement per step\n"
        f"- cluster: {sh(WL + ['version', '-o', 'json']).count('gitVersion') and json.loads(sh(WL + ['version', '-o', 'json']))['serverVersion']['gitVersion']}\n\n"
        "## Acceptance checks\n\n" + "\n".join(f"- [{'x' if ok else ' '}] {k}" for k, ok in checks.items()) + "\n")
    print(readme.read_text())


if __name__ == "__main__":
    main()
