"""Web dashboard + analyst chat.   uv run uvicorn app:app --port 8000"""
import json
import time
from pathlib import Path

import pandas as pd
import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from powercast import agent, db, tools

app = FastAPI(title="German power demand forecast", docs_url=None, redoc_url=None)
WEB = Path(__file__).parent / "web"
BACKTEST = Path(__file__).parent / "reports" / "backtest.json"
SOURCES = {"Wind": "wind", "Solar": "solar", "Bio, hydro, other RE": "other_re", "Gas": "gas",
           "Hard coal": "hard_coal", "Lignite": "lignite", "Other conventional": "other_conv"}
_cache: dict = {}


def _col(s):
    return [None if pd.isna(v) else round(float(v)) for v in s]


def _agent_online():
    if agent.LLM_BASE_URL:
        return True
    try:
        return requests.get(f"{agent.OLLAMA}/api/tags", timeout=1).ok
    except requests.RequestException:
        return False


def _dashboard():
    hourly = db.query("""SELECT ts_berlin, load_mwh, wind_onshore_mwh + wind_offshore_mwh AS wind,
        solar_mwh AS solar, biomass_mwh + hydro_mwh + other_renewables_mwh AS other_re, gas_mwh AS gas,
        hard_coal_mwh AS hard_coal, lignite_mwh AS lignite,
        pumped_storage_mwh + other_conventional_mwh AS other_conv
        FROM analytics.fct_power_hourly
        WHERE ts_utc >= (SELECT max(ts_utc) FROM analytics.fct_power_hourly) - INTERVAL 14 DAYS ORDER BY 1""")
    fc = db.query("""SELECT ts_berlin, forecast_mwh, baseline_mwh FROM analytics.fct_forecast_vs_actual
        WHERE ts_utc >= (SELECT max(ts_utc) FROM analytics.fct_power_hourly) - INTERVAL 14 DAYS""")
    live = db.query("""SELECT count(DISTINCT cast(ts_berlin AS date)) AS days,
        avg(abs_error_mwh / actual_mwh) * 100 AS mape, avg(baseline_abs_error_mwh / actual_mwh) * 100 AS base_mape
        FROM analytics.fct_forecast_vs_actual
        WHERE cast(ts_berlin AS date) IN (SELECT cast(ts_berlin AS date) FROM analytics.fct_forecast_vs_actual
            WHERE actual_mwh IS NOT NULL GROUP BY 1 HAVING count(*) >= 23)""").iloc[0]
    load = hourly[["ts_berlin", "load_mwh"]].merge(fc, on="ts_berlin", how="outer").sort_values("ts_berlin")
    latest = tools.get_forecast()
    latest.pop("hourly", None)
    last = pd.Timestamp(hourly.ts_berlin.max())
    return {
        "updated": last.isoformat(),
        "fresh": bool(pd.Timestamp.now(tz="Europe/Berlin").tz_localize(None) - last < pd.Timedelta(hours=36)),
        "forecast": latest,
        "live": {"days": int(live.days), "mape": float(live.mape), "base_mape": float(live.base_mape)}
        if live.days else None,
        "backtest": json.loads(BACKTEST.read_text()) if BACKTEST.exists() else None,
        "load": {"ts": load.ts_berlin.dt.strftime("%Y-%m-%dT%H:%M").tolist(), "actual": _col(load.load_mwh),
                 "forecast": _col(load.forecast_mwh), "baseline": _col(load.baseline_mwh)},
        "generation": {"ts": hourly.ts_berlin.dt.strftime("%Y-%m-%dT%H:%M").tolist(),
                       "series": {name: _col(hourly[c]) for name, c in SOURCES.items()}},
    }


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/dashboard")
def dashboard():
    if time.time() - _cache.get("at", 0) > 600:  # the data changes once a day; 10 min is plenty fresh
        _cache.update(data=_dashboard(), at=time.time())
    return _cache["data"] | {"agent_online": _agent_online()}


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@app.post("/api/ask")
def ask(q: Question):
    if not _agent_online():
        raise HTTPException(503, "The agent runs on a local LLM and is switched off in this deployment.")
    try:
        r = agent.ask(q.question)
    except OSError as e:  # LLM unreachable or timed out
        raise HTTPException(502, f"Could not reach the language model ({agent.MODEL}): {e}")
    return {"answer": r["answer"], "trace": r["trace"]}


@app.get("/healthz")
def health():
    return {"ok": True}
