from datetime import date

import pandas as pd
import pytest

from powercast.forecast import make_features, tomorrow_hours
from powercast.ingest import parse_smard
from powercast.tools import check_sql


def test_parse_smard_drops_future_nulls():
    df = parse_smard([[1797238800000, 72027.36], [1797242400000, None]], "load")
    assert len(df) == 1
    assert df.ts_utc[0] == pd.Timestamp("2026-12-14 09:00")


@pytest.mark.parametrize("today,n", [(date(2026, 3, 28), 23), (date(2026, 10, 24), 25), (date(2026, 6, 1), 24)])
def test_tomorrow_has_23_24_or_25_hours(today, n):
    hours = tomorrow_hours(today)
    assert len(hours) == n
    first = hours[0].tz_localize("UTC").tz_convert("Europe/Berlin")
    assert (first.hour, first.date()) == (0, today + pd.Timedelta(days=1))


def test_load_features_never_look_back_less_than_48h():
    idx = pd.date_range("2026-01-01", periods=24 * 20, freq="h")
    load = pd.Series(range(len(idx)), index=idx, dtype=float)
    f = make_features(load, load * 0)
    row = f.iloc[-1]
    assert row.lag_2d == row.load - 48 and row.lag_7d == row.load - 168 and row.lag_14d == row.load - 336


def test_holiday_feature():
    idx = pd.date_range("2026-12-24 23:00", periods=2, freq="h")  # = 25 Dec 00:00/01:00 Berlin
    f = make_features(pd.Series([1.0, 2.0], index=idx), pd.Series([0.0, 0.0], index=idx))
    assert (f.holiday_share == 1.0).all() and (f.xmas == 1).all()


@pytest.mark.parametrize("sql", [
    "SELECT * FROM analytics.fct_power_daily",
    "with x as (select 1) select * from x;",
    "select load_mwh, offset_col from t -- delete this comment",
])
def test_sql_allowed(sql):
    check_sql(sql)


@pytest.mark.parametrize("sql", [
    "DROP TABLE analytics.fct_power_daily",
    "select 1; delete from raw.smard",
    "select * from read_csv('/etc/passwd')",
    "select * from 'https://example.com/x.parquet'",
    "WITH x AS (DELETE FROM raw.smard RETURNING *) SELECT * FROM x",
    "ATTACH 'evil.db'",
    "select * from parquet_scan('x')",
])
def test_sql_rejected(sql):
    with pytest.raises(ValueError):
        check_sql(sql)


def test_records_are_strict_json():
    import json
    import pandas as pd
    from powercast.tools import _records
    df = pd.DataFrame({"ts": pd.to_datetime(["2026-12-21 00:00"]), "forecast": [1.23456], "actual": [float("nan")]})
    rec = _records(df)
    assert rec[0]["actual"] is None
    json.dumps(rec, allow_nan=False)  # raises if any NaN slips through
