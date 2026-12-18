"""The forecaster service: every minute, forecast checkout-api traffic for the
next 15, 30 and 60 minutes, turn it into replicas and worker nodes, and expose
everything as Prometheus metrics on :8000/metrics.

It reuses the extractor (m4/extract.py), the feature function (m5/features.py)
and the capacity model (m5/capacity.py) unchanged. The models are baked into
the image; capacity.yaml comes from the ConfigMap forecaster-config.
"""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import joblib
import requests
from prometheus_client import Gauge, start_http_server

from m4.extract import query_range
from m5.capacity import CFG, nodes_for, refresh_capacity, replicas_for
from m5.features import build_features

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("forecaster")

PROM_URL = os.getenv("PROM_URL", "http://prometheus-operated.monitoring:9090")
MODELS = {h: joblib.load(f"models/demand_h{h}.joblib") for h in (15, 30, 60)}
HEADROOM_RPS = {int(h): float(v) for h, v in CFG.get("headroom_rps", {}).items()}
DEMAND = 'namespace:http_requests:rate1m{namespace="checkout"}'

RPS = Gauge("checkout_http_rps_forecast", "Forecast checkout-api request rate", ["horizon"])
REPL = Gauge("checkout_replicas_required", "Replicas required for the forecast", ["horizon"])
NODES = Gauge("nodepool_nodes_required", "Worker nodes required for the forecast", ["nodepool", "horizon"])
LAST = Gauge("forecast_last_success_timestamp_seconds", "Last successful forecast run")
PPN = Gauge("capacity_pods_per_node", "checkout-api replicas that fit on one worker", ["nodepool"])


def fetch_recent(days=7, extra_minutes=60):
    """A week and a bit of request rate - enough for the last-week lag."""
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(days=days, minutes=extra_minutes)
    with requests.Session() as s:
        y = query_range(s, DEMAND, start, end)
    # one row per minute; short holes would break the lags
    return y.resample("1min").mean().interpolate(limit=5)


def main():
    import m4.extract
    m4.extract.PROM = PROM_URL          # the extractor's default is the port-forward
    import m5.capacity
    m5.capacity.PROM = PROM_URL

    log.info("headroom %s, models %s", HEADROOM_RPS, sorted(MODELS))
    start_http_server(8000)
    while True:
        try:
            y = fetch_recent(days=7, extra_minutes=60)   # chunked query_range
            ppn = refresh_capacity()                     # pods per node from the recorded pool signals
            PPN.labels(CFG["nodepool"]).set(ppn)
            for h, bundle in MODELS.items():
                X, _ = build_features(y, h)
                x_now = X[bundle["columns"]].iloc[[-1]]
                rps = float(bundle["model"].predict(x_now)[0])
                r = replicas_for(rps + HEADROOM_RPS.get(h, 0.0))   # size capacity with headroom
                RPS.labels(f"{h}m").set(rps)
                REPL.labels(f"{h}m").set(r)
                NODES.labels(CFG["nodepool"], f"{h}m").set(nodes_for(r))
            LAST.set_to_current_time()
            log.info("forecast ok: %s", {h: round(RPS.labels(f"{h}m")._value.get()) for h in MODELS})
        except Exception:
            log.exception("forecast failed")
        time.sleep(60)


if __name__ == "__main__":
    main()
