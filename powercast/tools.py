"""The analyst agent's tools. Shared by the Ollama agent (agent.py) and the MCP server (mcp_server.py)."""
import re
from datetime import date, timedelta

import pandas as pd

from powercast import db

MAX_ROWS = 200

SCHEMA_DOC = """Tables (German grid, hourly MWh; an hourly MWh value equals the average MW in that hour):
analytics.fct_power_hourly(ts_utc, ts_berlin, load_mwh, residual_load_mwh, wind_onshore_mwh,
  wind_offshore_mwh, solar_mwh, biomass_mwh, hydro_mwh, other_renewables_mwh, lignite_mwh,
  hard_coal_mwh, gas_mwh, pumped_storage_mwh, other_conventional_mwh, renewable_mwh,
  conventional_mwh, generation_mwh, renewable_share, temp_c)
analytics.fct_power_daily(day, hours, load_mwh, peak_load_mwh, min_load_mwh, renewable_mwh,
  conventional_mwh, wind_mwh, solar_mwh, renewable_share, avg_temp_c)   -- day = Berlin calendar day
analytics.fct_forecast_vs_actual(ts_utc, ts_berlin, forecast_mwh, baseline_mwh, actual_mwh,
  abs_error_mwh, baseline_abs_error_mwh, model, created_at)
Data: Bundesnetzagentur | SMARD.de (CC BY 4.0), temperatures from Open-Meteo."""

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|create|alter|truncate|grant|revoke|attach|detach|copy|"
    r"export|import|install|load|pragma|set|reset|call|checkpoint|vacuum|use)\b"
    r"|read_\w+\s*\(|\w+_scan\s*\(|glob\s*\(|'[^']*://|'/", re.I)


def check_sql(sql: str) -> str:
    """Allow one read-only SELECT. Raises ValueError otherwise.

    Defence in depth: on DuckDB the connection is also read_only with external access off;
    on Databricks give the app a token whose principal only has SELECT on the analytics schema.
    """
    s = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S).strip().rstrip(";").strip()
    if ";" in s:
        raise ValueError("Only one statement is allowed.")
    if not re.match(r"(select|with)\b", s, re.I):
        raise ValueError("Only SELECT queries are allowed.")
    if m := _FORBIDDEN.search(s):
        raise ValueError(f"Not allowed in a read-only query: {m.group(0)!r}")
    return s


def _records(df: pd.DataFrame):
    df = df.copy()
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]) or df[c].dtype == object:
            df[c] = df[c].astype(str)
    df = df.round(3).astype(object)
    return df.where(df.notna(), None).to_dict("records")  # NaN -> None, so results are valid JSON


def run_sql(sql: str) -> dict:
    """Run one read-only SELECT on the analytics tables. Returns at most 200 rows."""
    try:
        s = check_sql(sql)
        df = db.query(f"SELECT * FROM ({s}) q LIMIT {MAX_ROWS + 1}")
    except Exception as e:  # the model sees the error and can fix its query
        return {"error": str(e)[:500]}
    return {"rows": _records(df.head(MAX_ROWS)), "truncated": len(df) > MAX_ROWS}


def _day(d):
    return date.fromisoformat(str(d)[:10]) if d else None


def get_forecast(day: str = "") -> dict:
    """Hourly load forecast for a Berlin date (YYYY-MM-DD); default = latest forecast made.
    Includes actuals and errors when the day is already over."""
    d = _day(day) or db.query(
        "SELECT max(cast(ts_berlin as date)) d FROM analytics.fct_forecast_vs_actual").d[0]
    if d is None or pd.isna(d):
        return {"error": "No forecasts in the warehouse yet."}
    d = _day(d)
    df = db.query(f"""SELECT ts_berlin, forecast_mwh, baseline_mwh, actual_mwh
        FROM analytics.fct_forecast_vs_actual
        WHERE cast(ts_berlin as date) = DATE '{d.isoformat()}' ORDER BY ts_berlin""")
    if df.empty:
        return {"error": f"No forecast for {d}."}
    out = {"day": str(d), "hours": len(df),
           "forecast_total_mwh": round(float(df.forecast_mwh.sum())),
           "forecast_peak_mw": round(float(df.forecast_mwh.max())),
           "forecast_peak_hour_berlin": str(df.ts_berlin[df.forecast_mwh.idxmax()]),
           "hourly": _records(df)}
    if df.actual_mwh.notna().all():
        err = (df.forecast_mwh - df.actual_mwh).abs()
        out |= {"actual_total_mwh": round(float(df.actual_mwh.sum())),
                "mae_mwh": round(float(err.mean()), 1),
                "mape_pct": round(float(100 * (err / df.actual_mwh).mean()), 2),
                "baseline_mae_mwh": round(float((df.baseline_mwh - df.actual_mwh).abs().mean()), 1)}
    return out


def compare_with_last_year(day: str) -> dict:
    """Compare one Berlin day's load and generation with the same weekday 52 weeks earlier
    and with the same calendar date a year earlier."""
    d = _day(day)
    if not d:
        return {"error": "Give a date as YYYY-MM-DD."}
    same_weekday = d - timedelta(weeks=52)
    try:
        same_date = d.replace(year=d.year - 1)
    except ValueError:  # 29 February
        same_date = d.replace(year=d.year - 1, day=28)
    days = ", ".join(f"DATE '{x.isoformat()}'" for x in (d, same_weekday, same_date))
    df = db.query(f"""SELECT day, hours, load_mwh, peak_load_mwh, renewable_share, wind_mwh,
        solar_mwh, avg_temp_c FROM analytics.fct_power_daily WHERE day IN ({days})""")
    by = {_day(r["day"]): r for r in _records(df)}
    if d not in by:
        return {"error": f"No data for {d} (data may not be published yet)."}
    out = {"day": by[d]}
    for label, x in (("same_weekday_52_weeks_earlier", same_weekday), ("same_date_last_year", same_date)):
        if x in by:
            out[label] = by[x] | {"load_change_pct": round(100 * (by[d]["load_mwh"] / by[x]["load_mwh"] - 1), 2)}
    return out


TOOLS = {f.__name__: f for f in (run_sql, get_forecast, compare_with_last_year)}
