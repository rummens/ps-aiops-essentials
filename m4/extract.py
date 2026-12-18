"""Pull 4 weeks of recorded scaling signals from the Prometheus API in chunks.

    python m4/extract.py            # writes data/raw_extract.parquet

The forecaster, the backtests and the data-prep scripts import query_range()
from here, so it is the one place that talks to the range-query endpoint.
"""
import os
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

PROM = os.getenv("PROM_URL", "http://localhost:9090")
STEP = timedelta(seconds=60)
CHUNK = timedelta(days=7)

SIGNALS = {
    "cpu_usage_cores":    'nodepool:node_cpu_seconds:rate1m{nodepool="workers"}',
    "cpu_requests_cores": 'nodepool:kube_pod_container_resource_requests:sum{nodepool="workers",resource="cpu"}',
    "cpu_alloc_cores":    'nodepool:kube_node_status_allocatable:sum{nodepool="workers",resource="cpu"}',
    "http_rps":           'namespace:http_requests:rate1m{namespace="checkout"}',
}


def query_range(session, query, start, end, step=STEP, chunk=CHUNK):
    """Range query split into chunks that stay under the 11,000-point limit.

    Each chunk ends one step before the next one starts: both ends of a range
    query are inclusive, so otherwise every boundary point would appear twice.
    """
    frames = []
    t = start
    while t < end:
        chunk_end = min(t + chunk - step, end)
        r = session.post(f"{PROM}/api/v1/query_range", data={
            "query": query,
            "start": t.timestamp(),
            "end": chunk_end.timestamp(),
            "step": step.total_seconds(),
        }, timeout=60)
        r.raise_for_status()
        body = r.json()
        if body["status"] != "success":
            raise RuntimeError(body.get("error"))
        for series in body["data"]["result"]:
            frames.append(pd.DataFrame(series["values"], columns=["ts", "value"]))
        t = chunk_end + step
    if not frames:
        return pd.Series(dtype=float, name="value")
    df = pd.concat(frames, ignore_index=True)
    df["ts"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df["value"] = pd.to_numeric(df["value"])
    return df.set_index("ts")["value"]


def main():
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(days=28)

    with requests.Session() as s:
        raw = {name: query_range(s, q, start, end) for name, q in SIGNALS.items()}

    for name, series in raw.items():
        print(f"{name:20} {len(series):6} points  {series.index.min()} → {series.index.max()}")

    print("duplicate timestamps per signal:")
    for name, series in raw.items():
        print(" ", name, series.index.duplicated().sum())

    os.makedirs("data", exist_ok=True)
    pd.DataFrame(raw).to_parquet("data/raw_extract.parquet")
    print("saved data/raw_extract.parquet")


if __name__ == "__main__":
    main()
