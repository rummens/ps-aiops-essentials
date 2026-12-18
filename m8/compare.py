"""Compare scaling runs on the 3 measures: time-to-capacity, SLO breaches,
over-provisioned node hours.

    python m8/compare.py --node-hours --runs baseline-replay predictive
    python m8/compare.py --plot runs/comparison.png [--runs ...]
    python m8/compare.py --table [--runs baseline-replay predictive keda]

Each run is read from runs/<run>-timeline.csv (scripts/timeline.sh --metrics)
and runs/<run>-k6.json. Prometheus history isn't used: reset-history.sh wipes it.
Nodes needed per sample come from the actual request rate and the capacity
model, with the pods-per-node value recorded during that run.
"""
import argparse
import json
import os
import sys

import matplotlib
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import m5.capacity as cap  # noqa: E402
from timeline_summary import load as load_timeline, time_to_capacity  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

LABELS = {"baseline-replay": "reactive", "baseline": "reactive", "predictive": "predictive", "keda": "KEDA + forecast"}


def load_run(run):
    df, ev = load_timeline(f"runs/{run}-timeline.csv")
    samples = df[df["event"].isna()].set_index("ts")
    k6 = json.load(open(f"runs/{run}-k6.json"))
    start = pd.Timestamp(k6["run"]["start"])
    end = start + pd.Timedelta(milliseconds=k6["state"]["testRunDurationMs"])
    return samples, ev, k6, start, end


def nodes_needed(samples):
    ppn = samples["pods_per_node"].ffill().bfill().fillna(2)
    out = []
    for rps, p in zip(samples["rps"].ffill().fillna(0), ppn):
        cap.pods_per_node = int(p)
        out.append(cap.nodes_for(cap.replicas_for(rps)))
    return pd.Series(out, index=samples.index)


def window(samples, start, end):
    return samples.loc[start - pd.Timedelta(minutes=30):end + pd.Timedelta(minutes=15)]


def node_hours(run):
    samples, _, _, start, end = load_run(run)
    w = window(samples, start, end)
    extra = (w["worker_nodes"] - nodes_needed(w)).clip(lower=0)
    return float(extra.sum() * 15 / 3600)          # one sample every 15 s


def measures(run):
    samples, ev, k6, start, end = load_run(run)
    df, _ = load_timeline(f"runs/{run}-timeline.csv")
    ttc = time_to_capacity(df, ev)
    m = k6["metrics"]
    return {
        "time-to-capacity (s)": round(ttc),
        "slow requests": int(m.get("slow_requests", {}).get("values", {}).get("count", 0)),
        "p95 latency (ms)": round(m["http_req_duration"]["values"]["p(95)"]),
        "over-provisioned node hours": round(node_hours(run), 2),
    }


def per_minute_p95(k6, start):
    rows = {}
    for key, val in k6["metrics"].items():
        if key.startswith("http_req_duration{minute:"):
            minute = int(key.split(":")[1].rstrip("}"))
            rows[start + pd.Timedelta(minutes=minute)] = val["values"]["p(95)"]
    return pd.Series(rows).sort_index()


def plot(runs, out):
    panels = ["requests/s", "nodes present vs needed", "pool CPU utilization", "Pending pods", "p95 latency (ms)"]
    fig, axes = plt.subplots(len(panels), len(runs), figsize=(6 * len(runs), 13), sharey="row", squeeze=False)
    for c, run in enumerate(runs):
        samples, _, k6, start, end = load_run(run)
        w = window(samples, start, end)
        t = (w.index - start).total_seconds() / 60          # minutes since the ramp started
        axes[0][c].set_title(LABELS.get(run, run))
        axes[0][c].plot(t, w["rps"])
        axes[1][c].step(t, w["worker_nodes"], where="post", label="present")
        axes[1][c].step(t, nodes_needed(w), where="post", label="needed", linestyle="--")
        axes[1][c].legend(loc="upper left")
        axes[2][c].plot(t, w["pool_cpu_util"])
        axes[3][c].step(t, w["pending_pods"], where="post", color="tab:red")
        p95 = per_minute_p95(k6, start)
        axes[4][c].plot((p95.index - start).total_seconds() / 60, p95.values, color="tab:purple")
        axes[-1][c].set_xlabel("minutes since ramp start")
    for r, name in enumerate(panels):
        axes[r][0].set_ylabel(name)
    fig.tight_layout()
    fig.savefig(out, dpi=110)
    print("saved", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", nargs="+", default=["baseline-replay", "predictive"])
    ap.add_argument("--node-hours", action="store_true")
    ap.add_argument("--plot")
    ap.add_argument("--table", action="store_true")
    a = ap.parse_args()
    if a.node_hours:
        for run in a.runs:
            print(f"{LABELS.get(run, run):18} over-provisioned node hours: {node_hours(run):.2f}")
    if a.plot:
        plot(a.runs, a.plot)
    if a.table:
        table = pd.DataFrame({LABELS.get(r, r): measures(r) for r in a.runs})
        print(table.to_markdown())
