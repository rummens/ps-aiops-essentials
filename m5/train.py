"""Train the 30-minute demand forecast and compare it with predict_linear().

    python m5/train.py [--horizon 30]
"""
import argparse
import os
import sys

import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from m5.features import build_features  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon", type=int, default=30)
    horizon = ap.parse_args().horizon

    # build and clean the training table
    df = pd.read_parquet("data/training_dataset.parquet")
    y = df["http_rps"]
    X, target = build_features(y, horizon=horizon)
    valid = X.notna().all(axis=1) & target.notna() & ~df["gap"]
    X, target = X[valid], target[valid]
    print(X.shape, X.index.min(), X.index.max())

    # split by time: the last 7 days are the test week, no shuffling
    split = X.index.max() - pd.Timedelta(days=7)
    X_train, y_train = X[X.index <= split], target[X.index <= split]
    X_test, y_test = X[X.index > split], target[X.index > split]

    model = LinearRegression().fit(X_train, y_train)
    pred = pd.Series(model.predict(X_test), index=X_test.index)

    model_mae = mean_absolute_error(y_test, pred)
    base = pd.read_parquet("data/baseline_predict_linear.parquet")
    print(f"predict_linear {horizon}m MAE: {(base['pred'] - base['actual']).abs().mean():.1f} rps")
    print(f"regression     {horizon}m MAE: {model_mae:.1f} rps")

    coefs = pd.Series(model.coef_, index=X_train.columns)
    print(coefs.drop([c for c in coefs.index if c.startswith("hour_")]).sort_values().round(3).to_string())


if __name__ == "__main__":
    main()
