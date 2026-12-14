"""Day-ahead forecast of German grid load (next Berlin calendar day, hourly).

    python -m powercast.forecast             # train on all history, forecast tomorrow
    python -m powercast.forecast --backtest  # rolling-origin backtest vs. "same hour last week"

The forecast for day D+1 is made on day D, when SMARD only has data up to a few hours ago.
So every load feature is lagged by at least 48 h, in the backtest exactly as in production.
"""
import argparse
import json
from functools import lru_cache
from pathlib import Path

import holidays
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from powercast import db

TZ = "Europe/Berlin"
MODEL = "hgb-v1"
FEATURES = ["hour", "dow", "doy", "month", "holiday_share", "xmas", "temp_c",
            "lag_2d", "lag_7d", "lag_14d"]
REPORTS = Path("reports")


@lru_cache
def _holiday_share(year):
    """Fraction of the 16 Länder with a public holiday, per date (Corpus Christi is regional, etc.)."""
    states = holidays.Germany.subdivisions
    counts = {}
    for s in states:
        for d in holidays.Germany(subdiv=s, years=year):
            counts[d] = counts.get(d, 0) + 1
    return {d: n / len(states) for d, n in counts.items()}


def make_features(load: pd.Series, temp: pd.Series, until=None) -> pd.DataFrame:
    """load/temp indexed by naive-UTC hourly timestamps. Extends the index to `until` for forecasting."""
    end = max(load.index.max(), until or load.index.max())
    idx = pd.date_range(load.index.min(), end, freq="h")
    df = pd.DataFrame(index=idx)
    df["load"] = load.reindex(idx)
    df["temp_c"] = temp.reindex(idx)
    local = idx.tz_localize("UTC").tz_convert(TZ)
    df["hour"] = local.hour
    df["dow"] = local.day_of_week
    df["doy"] = local.day_of_year
    df["month"] = local.month
    dates = local.date
    df["holiday_share"] = [_holiday_share(d.year).get(d, 0.0) for d in dates]
    df["xmas"] = ((local.month == 12) & (local.day >= 24) | (local.month == 1) & (local.day == 1)).astype(int)
    # Continuous hourly index, so shift(n) is exactly n hours back. All lags >= 48 h (see module doc).
    df["lag_2d"] = df.load.shift(48)
    df["lag_7d"] = df.load.shift(168)
    df["lag_14d"] = df.load.shift(336)
    return df


def new_model():
    return HistGradientBoostingRegressor(max_iter=500, learning_rate=0.05, random_state=0)


def load_history():
    h = db.query("SELECT ts_utc, load_mwh FROM analytics.fct_power_hourly ORDER BY ts_utc")
    w = db.query("SELECT ts_utc, temp_c FROM analytics.stg_weather ORDER BY ts_utc")
    load = h.set_index(pd.to_datetime(h.ts_utc)).load_mwh.astype(float)
    temp = w.set_index(pd.to_datetime(w.ts_utc)).temp_c.astype(float)
    return load, temp


def metrics(y, yhat):
    err = (yhat - y).abs()
    return {"mae_mwh": round(err.mean(), 1), "mape_pct": round(100 * (err / y).mean(), 2)}


def backtest(df, folds=12, days=30):
    """Expanding-window, rolling-origin: train on everything before each 30-day test window."""
    data = df.dropna(subset=["load", "lag_14d"])
    last = data.index.max().floor("D")
    rows, preds = [], []
    for k in range(folds, 0, -1):
        start, end = last - pd.Timedelta(days=days * k), last - pd.Timedelta(days=days * (k - 1))
        train, test = data[data.index < start], data[(data.index >= start) & (data.index < end)]
        m = new_model().fit(train[FEATURES], train.load)
        p = pd.Series(m.predict(test[FEATURES]), index=test.index)
        preds.append(pd.DataFrame({"y": test.load, "model": p, "baseline": test.lag_7d}))
        rows.append({"fold_start": str(start.date()), "train_rows": len(train),
                     **{f"model_{k2}": v for k2, v in metrics(test.load, p).items()},
                     **{f"baseline_{k2}": v for k2, v in metrics(test.load, test.lag_7d).items()}})
    allp = pd.concat(preds)
    report = {
        "test_period": f"{allp.index.min().date()} .. {allp.index.max().date()}",
        "test_hours": len(allp),
        "model": metrics(allp.y, allp.model),
        "baseline_same_hour_last_week": metrics(allp.y, allp.baseline),
        "folds": rows,
    }
    report["mae_improvement_pct"] = round(
        100 * (1 - report["model"]["mae_mwh"] / report["baseline_same_hour_last_week"]["mae_mwh"]), 1)
    return report


def tomorrow_hours(today=None):
    """UTC hours of the next Berlin calendar day: 24, or 23/25 on DST change days."""
    today = today or pd.Timestamp.now(TZ).date()
    start = pd.Timestamp(today + pd.Timedelta(days=1), tz=TZ)
    end = pd.Timestamp(today + pd.Timedelta(days=2), tz=TZ)
    return pd.date_range(start, end, freq="h", inclusive="left").tz_convert("UTC").tz_localize(None)


def forecast_tomorrow():
    load, temp = load_history()
    hours = tomorrow_hours()
    df = make_features(load, temp, until=hours.max())
    train = df.dropna(subset=["load", "lag_14d"])
    X = df.loc[hours, FEATURES]
    if X[["lag_2d", "temp_c"]].isna().any().any():
        raise RuntimeError(f"Missing inputs for {hours[0]}..: run ingest first.\n{X[X.isna().any(axis=1)]}")
    m = new_model().fit(train[FEATURES], train.load)
    out = pd.DataFrame({
        "ts_utc": hours,
        "forecast_mwh": np.round(m.predict(X), 1),
        "baseline_mwh": df.loc[hours, "lag_7d"].to_numpy(),
        "model": MODEL,
        "created_at": pd.Timestamp.now("UTC").tz_localize(None).floor("s"),
    })
    db.replace_range("raw.forecasts", out)
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--backtest", action="store_true")
    if p.parse_args().backtest:
        load, temp = load_history()
        r = backtest(make_features(load, temp))
        REPORTS.mkdir(exist_ok=True)
        (REPORTS / "backtest.json").write_text(json.dumps(r, indent=2))
        print(pd.DataFrame(r["folds"]).to_string(index=False))
        print(json.dumps({k: v for k, v in r.items() if k != "folds"}, indent=2))
    else:
        out = forecast_tomorrow()
        local = out.ts_utc.dt.tz_localize("UTC").dt.tz_convert(TZ)
        print(f"Forecast for {local.iloc[0].date()} ({len(out)} h): "
              f"total {out.forecast_mwh.sum() / 1000:,.0f} GWh, peak {out.forecast_mwh.max():,.0f} MW")


if __name__ == "__main__":
    main()
