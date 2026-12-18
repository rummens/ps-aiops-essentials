"""One function builds every feature for a given forecast horizon (in minutes).

Calendar features use the TARGET time (now + horizon). Seasonal lags shift by a
day or a week minus the horizon, so a feature never looks past "now" - that's
the leakage rule, in one place. Every feature only looks backwards, so the
same function works for training, backtests and the live forecaster.

Hour columns come from get_dummies, so the input must span all 24 hours -
every caller passes at least a week of data.
"""
import pandas as pd


def build_features(y: pd.Series, horizon: int):
    target_time = y.index + pd.Timedelta(minutes=horizon)
    hours = pd.Series(target_time.hour, index=y.index)
    X = pd.get_dummies(hours, prefix="hour").astype(float)
    X["weekend"] = (target_time.dayofweek >= 5).astype(float)
    X["lag_now"] = y
    X["lag_15m"] = y.shift(15)
    X["rolling_15m"] = y.rolling(15).mean()
    X["same_time_yesterday"] = y.shift(1440 - horizon)
    X["same_time_last_week"] = y.shift(10080 - horizon)
    target = y.shift(-horizon)
    return X, target
