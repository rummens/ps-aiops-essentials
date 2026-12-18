"""Data prep for the backtest demos (run before recording, not on camera).

    python scripts/prepare_backtests.py baseline_ramp [--ramp-start "2026-12-16 09:00"]
    python scripts/prepare_backtests.py spikes

baseline_ramp  8 days ending 30 min after the ramp -> data/backtest_baseline_ramp.parquet
               With --ramp-start: a live reactive replay you just ran (extract it right
               away, before the next reset-history.sh). Without: the last complete
               weekday ramp of the generated history, which carries a simulated
               HPA and Cluster Autoscaler response.
spikes         8 days before each spike through 30 min after -> data/backtest_spikes.parquet

Columns: http_rps, spec_replicas, nodes (1-minute resolution). Needs the
Prometheus port-forward and .history/events.json from reset-history.sh.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import requests

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from m4.extract import query_range  # noqa: E402

SIGNALS = {
    "http_rps": 'namespace:http_requests:rate1m{namespace="checkout"}',
    # max() and count() merge the generated history with the live series
    "spec_replicas": 'max(kube_deployment_spec_replicas{namespace="checkout",deployment="checkout-api"})',
    "nodes": 'count(node:nodepool:info{nodepool="workers"})',
}


def extract(start, end):
    with requests.Session() as s:
        df = pd.DataFrame({k: query_range(s, q, start, end) for k, q in SIGNALS.items()})
    return df.reindex(pd.date_range(start, end, freq="1min", tz="UTC"))


def model_hashes():
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:12] for p in sorted((REPO / "models").glob("*.joblib"))}


def k8s_version():
    try:
        out = subprocess.run(["kubectl", "--kubeconfig", str(REPO / "capi-checkout.kubeconfig"), "version", "-o", "json"],
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)["serverVersion"]["gitVersion"]
    except Exception:
        return "unknown"


def check(df, name):
    longest = df["http_rps"].isna().astype(int).groupby(df["http_rps"].notna().cumsum()).sum().max()
    print(f"{name}: {len(df)} minutes, longest gap {longest} min, nodes {df['nodes'].min():.0f}-{df['nodes'].max():.0f}")
    if longest > 5:
        print("  WARNING: gap longer than 5 minutes in the window")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["baseline_ramp", "spikes"])
    ap.add_argument("--ramp-start", help="UTC start of a live reactive replay")
    a = ap.parse_args()
    events = json.load(open(REPO / ".history/events.json"))
    data = REPO / "data"

    if a.what == "baseline_ramp":
        if a.ramp_start:
            start = pd.Timestamp(a.ramp_start, tz="UTC")
            prof = json.load(open(REPO / ".history/events.json"))
            source = "live reactive replay"
            ramp_len = pd.Timestamp(prof["ramps"][-1]["end"]) - pd.Timestamp(prof["ramps"][-1]["start"])
            end_ramp = start + ramp_len
        else:
            last = events["ramps"][-1]
            start, end_ramp = pd.Timestamp(last["start"]), pd.Timestamp(last["end"])
            source = "generated history (simulated HPA and Cluster Autoscaler response)"
        df = extract(start - pd.Timedelta(days=8), end_ramp + pd.Timedelta(minutes=30))
        check(df, "baseline_ramp")
        df.to_parquet(data / "backtest_baseline_ramp.parquet")
        meta = {"ramp_start": str(start), "ramp_end": str(end_ramp), "source": source,
                "k6_profile": "load/profile.yaml", "created": str(pd.Timestamp.now(tz="UTC")),
                "kubernetes": k8s_version(), "models": model_hashes(),
                "node_join_minutes": events.get("node_join_minutes")}
        json.dump(meta, open(data / "backtest_baseline_ramp.meta.json", "w"), indent=2)
        print("saved data/backtest_baseline_ramp.parquet")
    else:
        a_ev = events["spike_a"][-1]          # the one in the test week
        b_ev = events["spike_b"]
        frames, metas = [], []
        for name, kind, ev in [("spike_a", "repeating", a_ev), ("spike_b", "unprecedented", b_ev)]:
            s, e = pd.Timestamp(ev["start"]), pd.Timestamp(ev["end"])
            df = extract(s - pd.Timedelta(days=8), e + pd.Timedelta(minutes=30))
            check(df, name)
            df["event"] = name
            frames.append(df)
            metas.append({"name": name, "kind": kind, "start": str(s), "end": str(e)})
        spikes = pd.concat(frames)
        spikes.index.name = "ts"
        spikes.to_parquet(data / "backtest_spikes.parquet")
        json.dump({"events": metas, "generator": "scripts/gen_history.py", "seed": events.get("seed")},
                  open(data / "backtest_spikes.meta.json", "w"), indent=2)
        print("saved data/backtest_spikes.parquet")


if __name__ == "__main__":
    main()
