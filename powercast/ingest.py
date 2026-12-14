"""Pull SMARD (Bundesnetzagentur | SMARD.de, CC BY 4.0) and Open-Meteo weather into raw tables.

    python -m powercast.ingest --days 1100   # first backfill (~3 years)
    python -m powercast.ingest               # daily: last 14 days + weather forecast
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd
import requests

from powercast import db

SMARD = "https://www.smard.de/app/chart_data/{f}/DE/"
# SMARD filter ids, each checked against the live API on 2026-12-14.
SERIES = {
    410: "load",
    4359: "residual_load",
    4067: "wind_onshore",
    1225: "wind_offshore",
    4068: "solar",
    4066: "biomass",
    1226: "hydro",
    1228: "other_renewables",
    1223: "lignite",
    4069: "hard_coal",
    4071: "gas",
    4070: "pumped_storage",
    1227: "other_conventional",
}

# Six big cities spread over the country; their mean temperature drives heating/cooling demand.
CITIES = {
    "Berlin": (52.52, 13.40), "Hamburg": (53.55, 9.99), "Munich": (48.14, 11.58),
    "Cologne": (50.94, 6.96), "Frankfurt": (50.11, 8.68), "Stuttgart": (48.78, 9.18),
}

http = requests.Session()
http.headers["User-Agent"] = "powercast/0.1 (student project)"


def _get(url, **params):
    r = http.get(url, params=params, timeout=60)
    r.raise_for_status()
    return r.json()


def parse_smard(series_json, name):
    """SMARD chunk -> rows. Future hours in the current week come as null and are dropped."""
    df = pd.DataFrame(series_json, columns=["ts_ms", "value_mwh"]).dropna()
    df["ts_utc"] = pd.to_datetime(df.ts_ms, unit="ms")
    df["series"] = name
    return df[["ts_utc", "series", "value_mwh"]]


def fetch_smard(start: pd.Timestamp) -> pd.DataFrame:
    start_ms = start.value // 10**6 - 7 * 24 * 3600 * 1000  # include the chunk that holds `start`
    jobs = []
    for fid, name in SERIES.items():
        index = _get(SMARD.format(f=fid) + "index_hour.json")["timestamps"]
        jobs += [(fid, name, t) for t in index if t >= start_ms]

    def one(job):
        fid, name, t = job
        return parse_smard(_get(SMARD.format(f=fid) + f"{fid}_DE_hour_{t}.json")["series"], name)

    with ThreadPoolExecutor(8) as pool:
        df = pd.concat(pool.map(one, jobs))
    return df[df.ts_utc >= start].drop_duplicates(["ts_utc", "series"])


def fetch_weather(start: date, end: date, forecast=False) -> pd.DataFrame:
    lat = ",".join(str(c[0]) for c in CITIES.values())
    lon = ",".join(str(c[1]) for c in CITIES.values())
    if forecast:  # recent past + next days; the archive API lags a few days behind
        res = _get("https://api.open-meteo.com/v1/forecast", latitude=lat, longitude=lon,
                   hourly="temperature_2m", timezone="GMT", past_days=7, forecast_days=3)
    else:
        res = _get("https://archive-api.open-meteo.com/v1/archive", latitude=lat, longitude=lon,
                   hourly="temperature_2m", timezone="GMT",
                   start_date=start.isoformat(), end_date=end.isoformat())
    frames = [
        pd.DataFrame({"ts_utc": pd.to_datetime(r["hourly"]["time"]), "city": city,
                      "temperature_c": r["hourly"]["temperature_2m"]})
        for city, r in zip(CITIES, res)
    ]
    return pd.concat(frames).dropna()


def run(days=14):
    db.ensure_tables()
    now = pd.Timestamp.now("UTC").tz_localize(None).floor("h")
    start = (now - pd.Timedelta(days=days)).floor("D")

    smard = fetch_smard(start)
    smard["loaded_at"] = now
    n = db.replace_range("raw.smard", smard, key="series")
    print(f"smard: {n} rows, {smard.ts_utc.min()} .. {smard.ts_utc.max()}")

    weather = []
    if days > 7:  # archive in yearly pieces to keep responses small
        y = start.date()
        while y < now.date() - timedelta(days=7):
            end = min(y + timedelta(days=365), now.date() - timedelta(days=6))
            weather.append(fetch_weather(y, end))
            y = end + timedelta(days=1)
    weather.append(fetch_weather(None, None, forecast=True))
    w = pd.concat(weather).drop_duplicates(["ts_utc", "city"], keep="last")
    w["loaded_at"] = now
    n = db.replace_range("raw.weather", w, key="city")
    print(f"weather: {n} rows, {w.ts_utc.min()} .. {w.ts_utc.max()}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=14)
    run(p.parse_args().days)
