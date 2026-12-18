"""Backtest the saved forecast models against past scaling events.

    python m6/backtest.py --event baseline_ramp
    python m6/backtest.py --data data/backtest_spikes.parquet --event spike_a
    python m6/backtest.py --data data/backtest_spikes.parquet --event spike_b
    python m6/backtest.py --summary
    python m6/backtest.py --headroom          # P90 under-forecast per horizon -> capacity.yaml

Plots go to data/backtest_<event>.png.
"""
import argparse
import json
import os
import sys

import joblib
import matplotlib
import pandas as pd
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from m5.capacity import nodes_for, replicas_for  # noqa: E402
import m5.capacity  # noqa: E402
from m5.features import build_features  # noqa: E402

matplotlib.use("Agg")
models = {h: joblib.load(f"models/demand_h{h}.joblib") for h in (15, 30, 60)}
# Backtests run offline: pods per node comes from the generated history's pool,
# not from the live cluster.
m5.capacity.pods_per_node = int(os.getenv("PODS_PER_NODE", "2"))

EVENTS = {
    "baseline_ramp": ("data/backtest_baseline_ramp.parquet", "data/backtest_baseline_ramp.meta.json"),
    "spike_a": ("data/backtest_spikes.parquet", "data/backtest_spikes.meta.json"),
    "spike_b": ("data/backtest_spikes.parquet", "data/backtest_spikes.meta.json"),
}


def backtest(y, h, start, end):
    """Every feature looks backwards only, so predicting the whole window at once
    gives exactly what the forecaster would have said minute by minute."""
    b = models[h]
    X, _ = build_features(y, h)
    X = X.loc[start:end, b["columns"]].dropna()
    return pd.Series(b["model"].predict(X), index=X.index + pd.Timedelta(minutes=h))


def load(event, data=None):
    path, meta_path = EVENTS[event]
    win = pd.read_parquet(data or path)
    meta = json.load(open(meta_path))
    if "event" in win.columns:                      # the spikes file holds both events
        win = win[win["event"] == event].drop(columns="event")
        ev = next(e for e in meta["events"] if e["name"] == event)
        start, end = pd.Timestamp(ev["start"]), pd.Timestamp(ev["end"])
    else:
        start, end = pd.Timestamp(meta["ramp_start"]), pd.Timestamp(meta["ramp_end"])
    return win, start, end


def reaction_times(win, start, end, fc30):
    def first_increase(s):
        up = s.diff().gt(0).loc[start - pd.Timedelta(minutes=60):end]
        return up.idxmax() if up.any() else pd.NaT
    hpa_t = first_increase(win["spec_replicas"])
    node_t = first_increase(win["nodes"])
    need = fc30.map(lambda r: nodes_for(replicas_for(r)))
    issued = need.index - pd.Timedelta(minutes=30)          # when that forecast was made
    asks = need.values > win["nodes"].reindex(issued).values
    fc_t = issued[asks].min() if asks.any() else pd.NaT
    return fc_t, hpa_t, node_t


def run(event, data=None, plot=True, quiet=False):
    win, start, end = load(event, data)
    fc30 = backtest(win["http_rps"], 30, start - pd.Timedelta(minutes=60), end)
    fc_t, hpa_t, node_t = reaction_times(win, start, end, fc30)
    lead = node_t - fc_t if pd.notna(fc_t) else pd.NaT
    if not quiet:
        print(f"{event}: {start:%a %Y-%m-%d %H:%M} -> {end:%H:%M} UTC")
        print("forecast asked:", fc_t, "| HPA:", hpa_t, "| node added:", node_t)
        print("lead over Cluster Autoscaler:", lead)

    if plot:
        ax = win["http_rps"].loc[start - pd.Timedelta("30min"):end].plot(label="actual", figsize=(12, 4))
        fc30.loc[start - pd.Timedelta("30min"):end].plot(ax=ax, label="forecast 30m")
        for t, lbl in [(fc_t, "forecast asks"), (hpa_t, "HPA"), (node_t, "node added")]:
            if pd.notna(t):
                ax.axvline(t, linestyle="--")
                ax.text(t, ax.get_ylim()[1], lbl, rotation=90, va="top")
        ax.set_title(f"{event}: 30-minute forecast vs actual")
        ax.legend(loc="lower right")
        ax.figure.tight_layout()
        ax.figure.savefig(f"data/backtest_{event}.png")
        matplotlib.pyplot.close(ax.figure)
        if not quiet:
            print(f"plot: data/backtest_{event}.png")

    rows = []
    for h in (15, 30, 60):
        # forecasts whose TARGET time falls in the event, so every horizon is judged on the same minutes
        f = backtest(win["http_rps"], h, start - pd.Timedelta(minutes=h), end - pd.Timedelta(minutes=h))
        a = win["http_rps"].reindex(f.index)
        need_f = f.map(lambda r: nodes_for(replicas_for(r)))
        need_a = a.map(lambda r: nodes_for(replicas_for(r)))
        rows.append({"horizon": h, "MAE": round((f - a).abs().mean(), 1),
                     "under": f"{(f < a).mean():.0%}", "shortfall_min": int((need_f < need_a).sum())})
        if not quiet:
            print(h, "MAE", rows[-1]["MAE"], "| under", rows[-1]["under"], "| shortfall min", rows[-1]["shortfall_min"])
    return {"event": event, "lead_min": None if pd.isna(lead) else round(lead.total_seconds() / 60, 1),
            "MAE_30m": rows[1]["MAE"], "shortfall_min_30m": rows[1]["shortfall_min"]}


def summary():
    table = pd.DataFrame([run(e, plot=False, quiet=True) for e in EVENTS]).set_index("event")
    table.columns = ["lead over CA (min)", "MAE 30m (rps)", "shortfall min (30m)"]
    table["lead over CA (min)"] = table["lead over CA (min)"].apply(lambda v: "none" if pd.isna(v) else v)
    print(table.to_string())


def headroom():
    """P90 of how far the forecast came in low on the test week, per horizon."""
    y = pd.read_parquet("data/training_dataset.parquet")["http_rps"]
    test_start = y.index.max() - pd.Timedelta(days=7)
    room = {}
    for h in (15, 30, 60):
        f = backtest(y, h, test_start, y.index.max() - pd.Timedelta(minutes=h))
        under = (y.reindex(f.index) - f).clip(lower=0)      # how far actual came in above the forecast
        room[h] = round(float(under[under > 0].quantile(0.9)), 1)
    cfg = yaml.safe_load(open("capacity.yaml"))
    cfg["headroom_rps"] = room
    yaml.safe_dump(cfg, open("capacity.yaml", "w"), sort_keys=False)
    print(room)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", default="baseline_ramp", choices=list(EVENTS))
    ap.add_argument("--data")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--headroom", action="store_true")
    a = ap.parse_args()
    if a.summary:
        summary()
    elif a.headroom:
        headroom()
    else:
        run(a.event, a.data)
