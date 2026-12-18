"""Turn the raw pull into the training dataset.

    python m4/clean.py      # reads data/raw_extract.parquet
                            # writes data/training_dataset.parquet (+ .meta.json, week.png)
"""
import json
import os
import sys

import matplotlib
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from m4.extract import SIGNALS  # noqa: E402

matplotlib.use("Agg")  # write files, don't open windows


def main():
    # 1. one complete 1-minute grid
    raw = pd.read_parquet("data/raw_extract.parquet")
    grid = pd.date_range(raw.index.min(), raw.index.max(), freq="1min", tz="UTC")
    df = raw.reindex(grid)
    print("missing minutes per signal:")
    print(df.isna().sum().to_string(), "\n")

    # 2. where are the gaps, and how long are they?
    gap = df["cpu_usage_cores"].isna()
    runs = gap.ne(gap.shift()).cumsum()[gap].value_counts()
    print("longest gaps (minutes):")
    print(runs.sort_values(ascending=False).head().to_string(), "\n")

    # 3. fill gaps of up to 5 minutes, flag the longer ones completely
    #    (interpolate(limit=5) alone would also fill the first 5 minutes of a long gap)
    run_len = gap.groupby(gap.ne(gap.shift()).cumsum()).transform("sum")
    long_gap = gap & (run_len > 5)
    filled = df.interpolate(method="time", limit_area="inside").mask(long_gap)
    filled["gap"] = long_gap
    print(int(gap.sum() - long_gap.sum()), "minutes filled,", int(long_gap.sum()), "minutes flagged\n")

    # 4. sanity checks
    ok = filled.dropna()
    assert (ok[["cpu_usage_cores", "cpu_requests_cores", "cpu_alloc_cores", "http_rps"]] >= 0).all().all()
    assert (ok["cpu_requests_cores"] <= ok["cpu_alloc_cores"]).all()
    print(len(filled), "rows; expected", 28 * 24 * 60, "\n")

    # 5. one look at the last week
    week = filled.loc[filled.index.max() - pd.Timedelta(days=7):]
    ax = week["http_rps"].plot(figsize=(12, 3), title="checkout-api requests/s, last 7 days")
    ax.figure.tight_layout()
    ax.figure.savefig("data/week.png")
    print("plot: data/week.png")

    # 6. save the dataset with how it was made
    filled.to_parquet("data/training_dataset.parquet")
    meta = {"step": "60s", "start": str(grid[0]), "end": str(grid[-1]),
            "signals": SIGNALS, "filled_max_minutes": 5,
            "extracted_at": pd.Timestamp.now(tz="UTC").isoformat()}
    json.dump(meta, open("data/training_dataset.meta.json", "w"), indent=2)
    print("saved data/training_dataset.parquet and data/training_dataset.meta.json")


if __name__ == "__main__":
    main()
