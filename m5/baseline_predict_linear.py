"""The number to beat: PromQL's predict_linear() 30 minutes ahead, on the test week.

    python m5/baseline_predict_linear.py    # writes data/baseline_predict_linear.parquet
"""
import os
import sys

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from m4.extract import query_range  # noqa: E402

PRED = 'predict_linear(namespace:http_requests:rate1m{namespace="checkout"}[30m], 1800)'
ACTUAL = 'namespace:http_requests:rate1m{namespace="checkout"}'


def main():
    # The test week: the last 7 days of the training dataset - the same window
    # the regression models are scored on.
    ds = pd.read_parquet("data/training_dataset.parquet")
    end = ds.index.max()
    start = end - pd.Timedelta(days=7)

    with requests.Session() as s:
        pred = query_range(s, PRED, start, end)
        actual = query_range(s, ACTUAL, start, end)

    # A prediction made at t is about t + 30m: shift it forward to line it up
    # with what actually happened. The pandas version of "offset 30m".
    aligned = pd.concat({"pred": pred.shift(30, freq="1min"), "actual": actual}, axis=1, sort=True).dropna()
    mae = (aligned["pred"] - aligned["actual"]).abs().mean()
    print(f"test week {start:%Y-%m-%d %H:%M} -> {end:%Y-%m-%d %H:%M} UTC, {len(aligned)} minutes")
    print(f"predict_linear 30m MAE: {mae:.1f} rps")
    aligned.to_parquet("data/baseline_predict_linear.parquet")


if __name__ == "__main__":
    main()
