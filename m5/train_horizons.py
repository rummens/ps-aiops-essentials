"""One model per horizon (15, 30, 60 minutes), saved for the forecaster.

    python m5/train_horizons.py    # writes models/demand_h{15,30,60}.joblib and data/forecast_day.png
"""
import os
import pathlib
import sys

import joblib
import matplotlib
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from m5.features import build_features  # noqa: E402

matplotlib.use("Agg")
HORIZONS = [15, 30, 60]


def main():
    df = pd.read_parquet("data/training_dataset.parquet")
    y = df["http_rps"]

    models, results = {}, {}
    for h in HORIZONS:
        X, target = build_features(y, horizon=h)
        valid = X.notna().all(axis=1) & target.notna() & ~df["gap"]
        X, target = X[valid], target[valid]
        split = X.index.max() - pd.Timedelta(days=7)
        tr, te = X.index <= split, X.index > split
        m = LinearRegression().fit(X[tr], target[tr])
        models[h] = m
        results[h] = mean_absolute_error(target[te], m.predict(X[te]))
    print("MAE (rps):", {h: round(v, 1) for h, v in results.items()})

    # error as a share of the average traffic in the test week
    mean_rps = y[y.index > split].mean()
    print("MAE / mean:", {h: f"{v / mean_rps:.1%}" for h, v in results.items()})

    # one test weekday, forecast aligned at the target time
    X30, _ = build_features(y, 30)
    test_days = [d for d in pd.unique(X30.index[X30.index > split].date) if pd.Timestamp(d).dayofweek < 5]
    day_label = str(test_days[-2] if len(test_days) > 1 else test_days[-1])
    day = X30.loc[day_label].dropna()
    pred = pd.Series(models[30].predict(day), index=day.index + pd.Timedelta(minutes=30))
    ax = y.loc[pred.index.min():pred.index.max()].plot(label="actual", figsize=(12, 3))
    pred.plot(ax=ax, label="forecast 30m")
    ax.set_title(f"30-minute forecast vs actual, {day_label}")
    ax.legend()
    ax.figure.tight_layout()
    ax.figure.savefig("data/forecast_day.png")
    print("plot: data/forecast_day.png")

    # save each model with the exact feature columns it expects
    pathlib.Path("models").mkdir(exist_ok=True)
    for h, m in models.items():
        joblib.dump({"model": m, "columns": list(m.feature_names_in_), "horizon": h},
                    f"models/demand_h{h}.joblib")
    print("saved", ", ".join(f"models/demand_h{h}.joblib" for h in HORIZONS))


if __name__ == "__main__":
    main()
