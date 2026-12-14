"""Dashboard + chat with the analyst agent.   uv run streamlit run app.py"""
import json
from pathlib import Path

import pandas as pd
import streamlit as st

from powercast import agent, db, tools

st.set_page_config(page_title="German power demand forecast", layout="wide")
st.title("German electricity demand: day-ahead forecast")


@st.cache_data(ttl=600)
def q(sql):
    return db.query(sql)


hourly = q("""SELECT ts_berlin, load_mwh, wind_onshore_mwh + wind_offshore_mwh AS wind, solar_mwh AS solar,
    biomass_mwh + hydro_mwh + other_renewables_mwh AS other_renewables, lignite_mwh AS lignite,
    hard_coal_mwh AS hard_coal, gas_mwh AS gas, pumped_storage_mwh + other_conventional_mwh AS other_conventional
    FROM analytics.fct_power_hourly
    WHERE ts_utc >= (SELECT max(ts_utc) FROM analytics.fct_power_hourly) - INTERVAL 14 DAYS ORDER BY 1""")
fc = q("""SELECT ts_berlin, forecast_mwh, baseline_mwh, actual_mwh FROM analytics.fct_forecast_vs_actual
    WHERE ts_utc >= (SELECT max(ts_utc) FROM analytics.fct_power_hourly) - INTERVAL 14 DAYS ORDER BY 1""")
latest = tools.get_forecast()
bt_path = Path("reports/backtest.json")
bt = json.loads(bt_path.read_text()) if bt_path.exists() else None

c = st.columns(4)
if "error" not in latest:
    c[0].metric(f"Forecast {latest['day']}: total", f"{latest['forecast_total_mwh'] / 1000:,.0f} GWh")
    c[1].metric("Forecast peak", f"{latest['forecast_peak_mw'] / 1000:,.1f} GW",
                help=f"at {latest['forecast_peak_hour_berlin']} (Berlin)")
if bt:
    c[2].metric("Backtest MAPE (model)", f"{bt['model']['mape_pct']} %",
                f"{bt['baseline_same_hour_last_week']['mape_pct']} % baseline", delta_color="off")
    c[3].metric("MAE vs. last-week baseline", f"-{bt['mae_improvement_pct']} %", help=bt["test_period"])
st.caption(f"Latest SMARD hour: {hourly.ts_berlin.max()} (Berlin)")

st.subheader("Load: actual vs. forecast (MWh per hour)")
chart = hourly.set_index("ts_berlin")[["load_mwh"]].rename(columns={"load_mwh": "actual"})
if not fc.empty:
    chart = chart.join(fc.set_index("ts_berlin")[["forecast_mwh", "baseline_mwh"]]
                       .rename(columns={"forecast_mwh": "forecast", "baseline_mwh": "baseline (last week)"}),
                       how="outer")
st.line_chart(chart)

st.subheader("Generation by source, last 14 days (MWh per hour)")
st.area_chart(hourly.set_index("ts_berlin").drop(columns="load_mwh"))

st.subheader("Ask the analyst")
st.caption("A local LLM (Ollama) with read-only SQL, forecast and year-on-year tools.")
if prompt := st.chat_input("e.g. How much did wind contribute last week compared with the same week last year?"):
    st.chat_message("user").write(prompt)
    with st.chat_message("assistant"):
        try:
            with st.spinner("Thinking..."):
                r = agent.ask(prompt)
            st.write(r["answer"])
            with st.expander("Tool calls"):
                st.json(r["trace"])
        except OSError:
            st.warning(f"The agent needs Ollama at {agent.OLLAMA} with the model {agent.MODEL}. "
                       "In the cloud deployment it is off; see the demo video in the README.")

st.divider()
st.caption("Data: Bundesnetzagentur | SMARD.de (CC BY 4.0). Weather: Open-Meteo.com (CC BY 4.0). "
           "Forecast: gradient-boosted trees on calendar, holiday, temperature and lagged load.")
