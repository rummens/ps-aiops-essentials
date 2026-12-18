"""Generate 4 weeks of history for the recorded scaling signals, as OpenMetrics.

Used by scripts/reset-history.sh - you normally don't run it by hand.

Everything comes from load/profile.yaml, so the history matches the live
k6 background traffic:
  * the weekday/weekend base curve, plus noise
  * the weekday morning ramp at --ramp-at
  * spike A every Monday, spike B once in the final week
  * 2 deliberate gaps (8 min and 40 min) for the cleaning demo
  * a simulated reactive response: HPA replicas (fast up, 5 min stabilized
    down) and Cluster Autoscaler nodes (added after --node-join-minutes,
    removed after 20 min unneeded)

Series written (1 sample per minute, 28 days ending at --end):
  namespace:http_requests:rate1m, namespace_container:container_cpu_usage_seconds:rate1m,
  nodepool:node_cpu_seconds:rate1m, nodepool:kube_node_status_allocatable:sum,
  nodepool:kube_pod_container_resource_requests:sum, nodepool:node_cpu_utilisation:ratio,
  node:nodepool:info, kube_deployment_spec_replicas
"""
import argparse
import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import yaml

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="load/profile.yaml")
    ap.add_argument("--out", default="history.om")
    ap.add_argument("--days", type=int, default=28)
    ap.add_argument("--end", help="UTC end time, ISO format (default: now, whole minute)")
    ap.add_argument("--ramp-at", help="HH:MM UTC, overrides ramp.at in the profile")
    ap.add_argument("--workers", default="worker-1,worker-2",
                    help="names of the 2 worker nodes that exist today (comma separated)")
    ap.add_argument("--control-plane", default="control-plane-1")
    ap.add_argument("--rps-per-replica", type=float, default=80.0,
                    help="traffic one replica handles at the HPA's 60%% CPU target")
    ap.add_argument("--pods-per-node", type=int, default=2,
                    help="checkout-api replicas that fit on one worker next to everything else")
    ap.add_argument("--node-join-minutes", type=int, default=2,
                    help="measured CAPD time from scale-up decision to Node Ready")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--events", default="", help="write event times (ramps, spikes) to this JSON file")
    return ap.parse_args()


def spike_shape(t, spike):
    """0..1: rise over rise_minutes, hold, drop back over the last rise_minutes."""
    rise = spike["rise_minutes"]
    up = np.clip((t + 1) / rise, 0, 1)
    down = np.clip((spike["minutes"] - t) / rise, 0, 1)
    return np.minimum(up, down)


def demand(index, profile, ramp_at, rng):
    """Request rate per minute: base curve + ramp + spikes, with noise."""
    minute_of_day = index.hour * 60 + index.minute
    weekend = index.dayofweek >= 5
    wd = np.array(profile["base"]["weekday"], dtype=float)
    we = np.array(profile["base"]["weekend"], dtype=float)
    h = index.hour.values
    frac = index.minute.values / 60.0
    base_wd = wd[h] + (wd[(h + 1) % 24] - wd[h]) * frac
    base_we = we[h] + (we[(h + 1) % 24] - we[h]) * frac
    rps = np.where(weekend, base_we, base_wd)

    # weekday morning ramp: base -> peak -> base
    r = profile["ramp"]
    start = int(ramp_at[:2]) * 60 + int(ramp_at[3:])
    rise, hold, fall = r["rise_minutes"], r["hold_minutes"], r["fall_minutes"]
    t = minute_of_day.values - start
    extra = max(0.0, r["peak_rps"] - wd[start // 60])
    shape = np.select(
        [(t >= 0) & (t < rise), (t >= rise) & (t < rise + hold), (t >= rise + hold) & (t < rise + hold + fall)],
        [t / rise, 1.0, 1 - (t - rise - hold) / fall], 0.0)
    rps = rps + np.where(weekend, 0.0, extra * shape)

    # spike A: every <weekday> at the same time, up to peak_rps
    a = profile["spikes"]["spike_a"]
    a_start = int(a["at"][:2]) * 60 + int(a["at"][3:])
    ta = minute_of_day.values - a_start
    on_a = (index.dayofweek == DAY_NAMES.index(a["weekday"])) & (ta >= 0) & (ta < a["minutes"])
    rps = np.where(on_a, rps + spike_shape(ta, a) * np.maximum(0, a["peak_rps"] - rps), rps)

    # day-to-day level, weekly growth, slow wander (AR(1)) and jitter
    days = (index.normalize() - index[0].normalize()).days.values
    day_level = rng.normal(1.0, profile.get("day_to_day", 0.0), days.max() + 1)[days]
    growth = (1 + profile.get("growth_per_week", 0.0)) ** ((index - index[-1]).total_seconds().values / 604800)
    phi = 0.98
    shocks = rng.normal(0.0, profile.get("wander", 0.0) * np.sqrt(1 - phi ** 2), len(index))
    wander = np.zeros(len(index))
    for i in range(1, len(index)):
        wander[i] = phi * wander[i - 1] + shocks[i]
    jitter = rng.normal(1.0, profile.get("noise", 0.03), len(index))
    rps = rps * day_level * growth * (1 + wander) * jitter
    return pd.Series(np.maximum(rps, 1.0), index=index), on_a


def add_spike_b(rps, profile, end):
    """Spike B: once, on the last weekday afternoon N days before the end."""
    b = profile["spikes"]["spike_b"]
    day = (end - timedelta(days=b["days_before_end"])).date()
    while pd.Timestamp(day).dayofweek >= 5 or pd.Timestamp(day).dayofweek == 0:
        day -= timedelta(days=1)  # a weekday that isn't the spike-A Monday
    start = pd.Timestamp(f"{day} {b['at']}", tz="UTC")
    t = ((rps.index - start).total_seconds() // 60).values
    window = (t >= 0) & (t < b["minutes"])
    lift = spike_shape(t[window], b) * np.maximum(0, b["peak_rps"] - rps.values[window])
    values = rps.to_numpy(copy=True)
    values[window] += lift
    return pd.Series(values, index=rps.index), start


def simulate_reactive(rps, args):
    """HPA replicas and worker node count, minute by minute."""
    replicas, nodes = [], []
    cur_r, cur_n = 2, 2
    pending_since = None      # minute when pods first did not fit
    unneeded_since = None
    downscale_window = []     # HPA scale-down stabilization: max recommendation of last 5 min
    for i, v in enumerate(rps.values):
        lagged = rps.values[max(0, i - 1)]          # ~1 min metrics + HPA sync lag
        want = max(2, min(20, math.ceil(lagged / args.rps_per_replica)))
        downscale_window = (downscale_window + [want])[-5:]
        cur_r = want if want > cur_r else max(downscale_window)
        fit = cur_n * args.pods_per_node
        if cur_r > fit:
            unneeded_since = None
            pending_since = i if pending_since is None else pending_since
            if i - pending_since >= args.node_join_minutes and cur_n < 6:
                cur_n = min(6, math.ceil(cur_r / args.pods_per_node))
                pending_since = None
        else:
            pending_since = None
            need = max(2, math.ceil(cur_r / args.pods_per_node))
            if need < cur_n:
                unneeded_since = i if unneeded_since is None else unneeded_since
                if i - unneeded_since >= 20:
                    cur_n -= 1
                    unneeded_since = None
            else:
                unneeded_since = None
        replicas.append(cur_r)
        nodes.append(cur_n)
    return pd.Series(replicas, index=rps.index), pd.Series(nodes, index=rps.index)


def main():
    args = parse_args()
    profile = yaml.safe_load(open(args.profile))
    ramp_at = args.ramp_at or profile["ramp"]["at"]
    rng = np.random.default_rng(args.seed)
    end = pd.Timestamp(args.end) if args.end else pd.Timestamp(datetime.now(timezone.utc))
    end = end.tz_convert("UTC") if end.tzinfo else end.tz_localize("UTC")
    end = end.floor("min")
    index = pd.date_range(end - pd.Timedelta(days=args.days), end, freq="1min", tz="UTC")

    rps, _ = demand(index, profile, ramp_at, rng)
    rps, spike_b_start = add_spike_b(rps, profile, end)
    replicas, nodes = simulate_reactive(rps, args)

    scheduled = np.minimum(replicas, nodes * args.pods_per_node)
    cpu_per_req = 0.3 / args.rps_per_replica            # HPA target: 60% of a 500m request
    app_cpu = rps * cpu_per_req + scheduled * 0.005
    node_cpu = app_cpu + nodes * 0.25                   # system, DaemonSets, monitoring
    alloc_cpu = nodes * 2.0
    alloc_mem = nodes * 4.0 * 2**30
    other_cpu = nodes * 0.3 + 0.45                      # DaemonSets + monitoring stack
    other_mem = nodes * 0.35 * 2**30 + 1.0 * 2**30
    req_cpu = other_cpu + scheduled * 0.5
    req_mem = other_mem + scheduled * 256 * 2**20

    # 2 deliberate gaps, the same for every series: an 8-minute scrape outage and a
    # 40-minute Prometheus restart, both in the second week (training data).
    # Range queries bridge anything shorter than the 5-minute lookback, so the
    # short gap shows up as about 4 missing minutes.
    gap = pd.Series(False, index=index)
    g1 = index[0] + pd.Timedelta(days=9, hours=3, minutes=17)
    g2 = index[0] + pd.Timedelta(days=12, hours=13, minutes=5)
    gap[(index >= g1) & (index < g1 + pd.Timedelta(minutes=8))] = True
    gap[(index >= g2) & (index < g2 + pd.Timedelta(minutes=40))] = True

    workers = args.workers.split(",")
    ts = index.as_unit("s").asi8  # unix seconds
    keep = ~gap.values

    with open(args.out, "w") as f:
        def family(name, series_list):
            f.write(f"# HELP {name} generated history (scripts/gen_history.py)\n# TYPE {name} gauge\n")
            for labels, values, mask in series_list:
                lbl = ",".join(f'{k}="{v}"' for k, v in labels.items())
                m = keep & mask
                for t, v in zip(ts[m], np.asarray(values, dtype=float)[m]):
                    f.write(f"{name}{{{lbl}}} {v:.6g} {t}\n")

        allm = np.ones(len(index), dtype=bool)
        family("namespace:http_requests:rate1m", [({"namespace": "checkout"}, rps, allm)])
        family("namespace_container:container_cpu_usage_seconds:rate1m",
               [({"container": "checkout-api", "namespace": "checkout"}, app_cpu, allm)])
        family("nodepool:node_cpu_seconds:rate1m", [({"nodepool": "workers"}, node_cpu, allm)])
        family("nodepool:kube_node_status_allocatable:sum", [
            ({"nodepool": "workers", "resource": "cpu"}, alloc_cpu, allm),
            ({"nodepool": "workers", "resource": "memory"}, alloc_mem, allm)])
        family("nodepool:kube_pod_container_resource_requests:sum", [
            ({"nodepool": "workers", "resource": "cpu"}, req_cpu, allm),
            ({"nodepool": "workers", "resource": "memory"}, req_mem, allm)])
        family("nodepool:node_cpu_utilisation:ratio", [({"nodepool": "workers"}, node_cpu / alloc_cpu, allm)])
        info = [({"node": args.control_plane, "nodepool": "control-plane"}, np.ones(len(index)), allm)]
        names = workers + [f"capi-checkout-md-0-hist{i}" for i in range(3, 7)]
        for i, name in enumerate(names):
            info.append(({"node": name, "nodepool": "workers"}, np.ones(len(index)), (nodes.values > i)))
        family("node:nodepool:info", info)
        family("kube_deployment_spec_replicas",
               [({"deployment": "checkout-api", "namespace": "checkout"}, replicas, allm)])
        f.write("# EOF\n")

    if args.events:
        import json
        a = profile["spikes"]["spike_a"]
        mondays = [d for d in pd.unique(index.date) if pd.Timestamp(d).dayofweek == DAY_NAMES.index(a["weekday"])]
        r = profile["ramp"]
        ramp_len = r["rise_minutes"] + r["hold_minutes"] + r["fall_minutes"]
        weekdays = [d for d in pd.unique(index.date)[:-1] if pd.Timestamp(d).dayofweek < 5]
        events = {
            "end": str(index[-1]), "ramp_at": ramp_at, "seed": args.seed,
            "node_join_minutes": args.node_join_minutes,
            "ramps": [{"start": f"{d} {ramp_at}:00+00:00",
                       "end": str(pd.Timestamp(f"{d} {ramp_at}", tz="UTC") + pd.Timedelta(minutes=ramp_len))}
                      for d in weekdays],
            "spike_a": [{"start": f"{d} {a['at']}:00+00:00",
                         "end": str(pd.Timestamp(f"{d} {a['at']}", tz="UTC") + pd.Timedelta(minutes=a["minutes"]))}
                        for d in mondays if pd.Timestamp(f"{d} {a['at']}", tz="UTC") < index[-1]],
            "spike_b": {"start": str(spike_b_start),
                        "end": str(spike_b_start + pd.Timedelta(minutes=profile["spikes"]["spike_b"]["minutes"]))},
        }
        json.dump(events, open(args.events, "w"), indent=2)

    print(f"history {index[0]} -> {index[-1]}, ramp {ramp_at} UTC on weekdays, "
          f"spike B at {spike_b_start}, peak {rps.max():.0f} rps, max nodes {nodes.max()}")


if __name__ == "__main__":
    main()
