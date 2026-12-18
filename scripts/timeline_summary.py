"""Summary for a timeline CSV written by scripts/timeline.sh.

Prints the event times and time-to-capacity. With --k6 it also reads the k6
summary and prints a small markdown report (redirect it into runs/<run>.md).

time-to-capacity = first Pending pod -> last pod Ready, counted from the ramp
start on. Pods that go Pending before the ramp (an early floor raise, KEDA
acting on the forecast) aren't waited on by any user. A run where no pod went
Pending after the ramp started had its capacity in place: 0 s.
"""
import argparse
import json

import pandas as pd

def load(path):
    df = pd.read_csv(path, parse_dates=["ts"])
    events = df[df["event"].notna()].drop_duplicates("event").set_index("event")["ts"]
    return df, events


def time_to_capacity(df, ev):
    s = df[df["event"].isna()]
    if "ramp_start" in ev:
        s = s[s["ts"] >= ev["ramp_start"]]
    pending = s[s["pending_pods"] > 0]
    if pending.empty:
        return 0.0
    first = pending["ts"].iloc[0]
    after = s[(s["ts"] > first) & (s["pending_pods"] == 0) & (s["ready_replicas"] == s["spec_replicas"])]
    return (after["ts"].iloc[0] - first).total_seconds() if not after.empty else float("nan")


def summarize(path, k6=None):
    df, ev = load(path)
    t0 = ev.get("ramp_start", df["ts"].iloc[0])
    lines = []
    for name, t in sorted(ev.items(), key=lambda kv: kv[1]):
        lines.append(f"| {name:<17} | {t:%H:%M:%S} | {(t - t0).total_seconds():+6.0f} s |")
    ttc = time_to_capacity(df, ev)
    node_gap = ""
    if "scale_up" in ev and "node_ready" in ev:
        node_gap = f"{(ev['node_ready'] - ev['scale_up']).total_seconds():.0f} s"

    out = [f"## {path}", "", "| event | time (UTC) | since ramp start |", "|---|---|---|", *lines, "",
           f"- time-to-capacity (first Pending -> last pod Ready, after ramp start): **{ttc:.0f} s**",
           f"- scale-up decision -> node Ready: {node_gap or 'n/a'}",
           f"- max worker nodes: {df['worker_nodes'].max()}, max Pending pods: {df['pending_pods'].max()}"]
    if k6:
        m = json.load(open(k6))["metrics"]
        p95 = m["http_req_duration"]["values"]["p(95)"]
        slow = m.get("slow_requests", {}).get("values", {}).get("count", 0)
        total = m["http_reqs"]["values"]["count"]
        out += [f"- k6 p95 latency: **{p95:.0f} ms**",
                f"- slow requests (> 500 ms or failed): **{slow:.0f}** of {total:.0f}"]
    print("\n".join(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--k6")
    a = ap.parse_args()
    summarize(a.csv, a.k6)
