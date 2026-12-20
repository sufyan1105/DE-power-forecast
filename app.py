"""Dashboard + chat with the analyst agent.   uv run streamlit run app.py"""
import json
from pathlib import Path

import altair as alt
import pandas as pd
import requests
import streamlit as st

from powercast import agent, db, tools

st.set_page_config(page_title="German power demand forecast", page_icon="⚡", layout="wide")

INK, MUTED, GRID = "#F8FAFC", "#94A3B8", "#1E293B"
GREEN, AMBER = "#22C55E", "#F59E0B"
SOURCES = {  # renewables first, so they stack at the bottom
    "Wind": "#38BDF8", "Solar": "#FACC15", "Bio, hydro, other RE": "#4ADE80",
    "Gas": "#FB923C", "Hard coal": "#94A3B8", "Lignite": "#A8734A", "Other conventional": "#475569",
}

st.markdown("""<style>
/* scroll the browser window, not Streamlit's inner box */
html, body, .stApp, [data-testid="stAppViewContainer"], .stMain {height: auto !important; overflow: visible !important; position: static !important;}
.block-container {padding-top: 2.2rem; max-width: 1240px;}
.eyebrow {font: 600 .75rem 'Fira Code', monospace; letter-spacing: .12em; color: #94A3B8; text-transform: uppercase;}
h1.title {font-size: 2.1rem; font-weight: 700; margin: .2rem 0 .4rem; padding: 0;}
.status {display: inline-flex; gap: .5rem; align-items: center; font-size: .85rem; color: #94A3B8;}
.dot {width: .55rem; height: .55rem; border-radius: 50%;}
.kpis {display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 1rem; margin: 1.4rem 0 .6rem;}
.kpi {background: #1B2336; border: 1px solid #273349; border-radius: 12px; padding: 1rem 1.15rem;}
.kpi .label {font-size: .8rem; color: #94A3B8; font-weight: 500;}
.kpi .value {font: 600 1.85rem 'Fira Code', monospace; font-variant-numeric: tabular-nums; margin: .25rem 0 .15rem; color: #F8FAFC;}
.kpi .value small {font-size: .95rem; color: #94A3B8; font-weight: 500;}
.kpi .sub {font-size: .8rem; color: #94A3B8;}
.kpi .good {color: #22C55E; font-weight: 600;}
h3.section {font-size: 1.15rem; font-weight: 600; margin: 1.8rem 0 .1rem;}
p.hint {color: #94A3B8; font-size: .88rem; margin: 0 0 .6rem;}
.share {display: grid; grid-template-columns: 1fr auto; gap: .35rem .8rem; font-size: .88rem; align-items: center;}
.share .bar {grid-column: 1 / 3; height: 6px; border-radius: 3px; background: #273349; margin-bottom: .45rem;}
.share .bar span {display: block; height: 100%; border-radius: 3px;}
.share b {font-family: 'Fira Code', monospace; font-weight: 500; font-variant-numeric: tabular-nums;}
.footer {color: #64748B; font-size: .8rem; margin-top: 2.5rem; border-top: 1px solid #1E293B; padding-top: 1rem;}
.footer a {color: #94A3B8;}
</style>""", unsafe_allow_html=True)


@st.cache_data(ttl=600)
def q(sql):
    return db.query(sql)


@st.cache_data(ttl=60)
def agent_online():
    if agent.LLM_BASE_URL:
        return True
    try:
        return requests.get(f"{agent.OLLAMA}/api/tags", timeout=1).ok
    except requests.RequestException:
        return False


def chart_style(c, height):
    return (c.properties(height=height, background="transparent")
            .configure_view(stroke=None)
            .configure_axis(labelColor=MUTED, titleColor=MUTED, gridColor=GRID, domainColor=GRID,
                            tickColor=GRID, labelFont="Fira Sans", titleFont="Fira Sans", labelFontSize=11)
            .configure_legend(labelColor=INK, labelFont="Fira Sans", labelFontSize=12, orient="top",
                              title=None, symbolStrokeWidth=2.5, columnPadding=18))


hourly = q("""SELECT ts_berlin, load_mwh, wind_onshore_mwh + wind_offshore_mwh AS wind, solar_mwh AS solar,
    biomass_mwh + hydro_mwh + other_renewables_mwh AS other_re, gas_mwh AS gas, hard_coal_mwh AS hard_coal,
    lignite_mwh AS lignite, pumped_storage_mwh + other_conventional_mwh AS other_conv
    FROM analytics.fct_power_hourly
    WHERE ts_utc >= (SELECT max(ts_utc) FROM analytics.fct_power_hourly) - INTERVAL 14 DAYS ORDER BY 1""")
fc = q("""SELECT ts_berlin, forecast_mwh, baseline_mwh, actual_mwh FROM analytics.fct_forecast_vs_actual
    WHERE ts_utc >= (SELECT max(ts_utc) FROM analytics.fct_power_hourly) - INTERVAL 14 DAYS ORDER BY 1""")
live = q("""SELECT count(DISTINCT cast(ts_berlin AS date)) AS days,
    avg(abs_error_mwh / actual_mwh) * 100 AS mape, avg(baseline_abs_error_mwh / actual_mwh) * 100 AS base_mape
    FROM analytics.fct_forecast_vs_actual
    WHERE cast(ts_berlin AS date) IN (SELECT cast(ts_berlin AS date) FROM analytics.fct_forecast_vs_actual
        WHERE actual_mwh IS NOT NULL GROUP BY 1 HAVING count(*) >= 23)""")
latest = tools.get_forecast()
bt_path = Path("reports/backtest.json")
bt = json.loads(bt_path.read_text()) if bt_path.exists() else None

# ---- header -------------------------------------------------------------------------------
last = pd.Timestamp(hourly.ts_berlin.max())
fresh = pd.Timestamp.now(tz="Europe/Berlin").tz_localize(None) - last < pd.Timedelta(hours=36)
st.markdown(f"""<div class="eyebrow">Germany · national grid · day-ahead</div>
<h1 class="title">Electricity demand forecast</h1>
<div class="status"><span class="dot" style="background:{GREEN if fresh else AMBER}"></span>
{"Data through" if fresh else "Stale: last data"} {last:%a %d %b, %H:%M} Berlin time · refreshed every morning</div>""",
            unsafe_allow_html=True)

# ---- KPIs ---------------------------------------------------------------------------------
cards = []
if "error" not in latest:
    day = pd.Timestamp(latest["day"])
    peak = pd.Timestamp(latest["forecast_peak_hour_berlin"])
    cards += [("Forecast demand", f"{latest['forecast_total_mwh'] / 1000:,.0f}<small> GWh</small>",
               f"{day:%A %d %b}"),
              ("Forecast peak", f"{latest['forecast_peak_mw'] / 1000:,.1f}<small> GW</small>", f"at {peak:%H:%M}")]
if live.days[0]:
    r = live.iloc[0]
    cards.append(("Live forecast error", f"{r.mape:.1f}<small> % MAPE</small>",
                  f"{r.days:.0f} days scored · baseline {r.base_mape:.1f} %"))
if bt:
    cards.append(("Backtest error", f"{bt['model']['mape_pct']:.1f}<small> % MAPE</small>",
                  f"12 × 30 days · <span class='good'>−{bt['mae_improvement_pct']:.0f} % MAE</span> vs. baseline"))
st.markdown('<div class="kpis">' + "".join(
    f'<div class="kpi"><div class="label">{a}</div><div class="value">{b}</div><div class="sub">{c}</div></div>'
    for a, b, c in cards) + "</div>", unsafe_allow_html=True)

# ---- load vs forecast ---------------------------------------------------------------------
st.markdown('<h3 class="section">Load: actual vs. forecast</h3><p class="hint">GW, hourly, Berlin time. '
            'The baseline is the same hour one week earlier.</p>', unsafe_allow_html=True)
lines = hourly[["ts_berlin", "load_mwh"]].rename(columns={"load_mwh": "Actual"})
if not fc.empty:
    lines = lines.merge(fc.rename(columns={"forecast_mwh": "Forecast", "baseline_mwh": "Baseline (last week)"})
                        [["ts_berlin", "Forecast", "Baseline (last week)"]], on="ts_berlin", how="outer")
long = lines.melt("ts_berlin", var_name="series", value_name="mwh")  # NaNs break the line at gaps
long["gw"] = long.mwh / 1000
order = ["Actual", "Forecast", "Baseline (last week)"]
color = alt.Color("series:N", scale=alt.Scale(domain=order, range=[INK, GREEN, "#64748B"]), sort=order)
dash = alt.StrokeDash("series:N", scale=alt.Scale(domain=order, range=[[1, 0], [6, 3], [2, 3]]), legend=None)
x = alt.X("ts_berlin:T", title=None, axis=alt.Axis(format="%a %d", tickCount="day", grid=False))
base = alt.Chart(long).encode(x=x)
hover = alt.selection_point(fields=["ts_berlin"], nearest=True, on="pointerover", empty=False)
layers = [
    base.mark_line(strokeWidth=2).encode(y=alt.Y("gw:Q", title="GW", scale=alt.Scale(zero=False)),
                                         color=color, strokeDash=dash),
    base.mark_rule(color="#475569").encode(
        opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("ts_berlin:T", title="Hour", format="%a %d %b %H:%M")] + [
            alt.Tooltip(f"{s}:Q", format=",.0f", title=f"{s} (MWh)") for s in order if s in lines]
    ).transform_pivot("series", value="mwh", groupby=["ts_berlin"]).add_params(hover),
]
if "error" not in latest:
    band = pd.DataFrame({"start": [day], "end": [day + pd.Timedelta(days=1)], "label": ["Tomorrow"]})
    layers.insert(0, alt.Chart(band).mark_rect(color=GREEN, opacity=.07).encode(x="start:T", x2="end:T"))
    layers.append(alt.Chart(band).mark_text(align="left", dx=6, dy=10, color=GREEN, font="Fira Sans",
                                            fontWeight=600, fontSize=11)
                  .encode(x="start:T", y=alt.value(0), text="label"))
st.altair_chart(chart_style(alt.layer(*layers), 340), use_container_width=True, theme=None)

# ---- generation mix -----------------------------------------------------------------------
st.markdown('<h3 class="section">Generation mix, last 14 days</h3><p class="hint">GW, stacked. '
            'Renewables at the bottom.</p>', unsafe_allow_html=True)
cols = dict(zip(["wind", "solar", "other_re", "gas", "hard_coal", "lignite", "other_conv"], SOURCES))
gen = hourly.rename(columns=cols)[["ts_berlin", *SOURCES]]
gl = gen.melt("ts_berlin", var_name="source", value_name="mwh")
gl["gw"], gl["rank"] = gl.mwh / 1000, gl.source.map({s: i for i, s in enumerate(SOURCES)})
left, right = st.columns([3.2, 1], gap="large")
with left:
    area = alt.Chart(gl).mark_area(opacity=.9, interpolate="monotone").encode(
        x=x, y=alt.Y("gw:Q", title="GW", stack="zero"),
        color=alt.Color("source:N", scale=alt.Scale(domain=list(SOURCES), range=list(SOURCES.values())),
                        sort=list(SOURCES), legend=alt.Legend(columns=4)),
        order=alt.Order("rank:Q"),
        tooltip=[alt.Tooltip("ts_berlin:T", title="Hour", format="%a %d %b %H:%M"), "source:N",
                 alt.Tooltip("mwh:Q", format=",.0f", title="MWh")])
    st.altair_chart(chart_style(area, 320), use_container_width=True, theme=None)
with right:
    tot = gen[list(SOURCES)].sum()
    share = tot / tot.sum() * 100
    re = share.iloc[:3].sum()
    rows = "".join(f'<span>{s}</span><b>{v:.0f} %</b><div class="bar"><span style="width:{v:.1f}%;'
                   f'background:{SOURCES[s]}"></span></div>' for s, v in share.items())
    st.markdown(f'<div class="kpi" style="margin-top:.4rem"><div class="label">Renewable share, 14 days</div>'
                f'<div class="value">{re:.0f}<small> %</small></div><div class="share" style="margin-top:.8rem">'
                f'{rows}</div></div>', unsafe_allow_html=True)

# ---- backtest -----------------------------------------------------------------------------
if bt:
    st.markdown('<h3 class="section">Backtest: model vs. baseline</h3><p class="hint">MAPE per 30-day window. '
                'The model is retrained on all earlier data before each window and never sees load from the '
                'last 48 hours.</p>', unsafe_allow_html=True)
    f = pd.DataFrame(bt["folds"])
    fl = pd.concat([f.assign(model="Gradient boosting", mape=f.model_mape_pct),
                    f.assign(model="Same hour last week", mape=f.baseline_mape_pct)])
    fl["window"] = pd.to_datetime(fl.fold_start).dt.strftime("%b %y")
    bars = alt.Chart(fl).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X("window:N", title=None, sort=None, axis=alt.Axis(labelAngle=0, labelOverlap="greedy")),
        xOffset=alt.XOffset("model:N", sort=["Gradient boosting"]),
        y=alt.Y("mape:Q", title="MAPE %"),
        color=alt.Color("model:N", scale=alt.Scale(domain=["Gradient boosting", "Same hour last week"],
                                                   range=[GREEN, "#475569"])),
        tooltip=["window:N", "model:N", alt.Tooltip("mape:Q", format=".2f", title="MAPE %")])
    st.altair_chart(chart_style(bars, 240), use_container_width=True, theme=None)

# ---- agent --------------------------------------------------------------------------------
st.markdown('<h3 class="section">Ask the analyst</h3><p class="hint">An LLM agent with three tools: read-only SQL, '
            'the forecast, and a year-on-year comparison. Also available as an MCP server.</p>',
            unsafe_allow_html=True)
online = agent_online()
examples = ["What is the forecast for tomorrow and when is the peak?",
            "How much did wind contribute last week compared with the same week last year?",
            "What was the average load yesterday?"]
if not online:
    st.info("The agent runs on a local LLM, so it is switched off in this public deployment. "
            "Run the app locally to use it; the README has the eval results.", icon=":material/info:")
picked = st.pills("Try", examples, label_visibility="collapsed", disabled=not online)
with st.container():  # inside a container the input sits inline, not pinned to the bottom of the window
    prompt = st.chat_input("Ask about German demand, generation or the forecast", disabled=not online) or picked
if prompt and online:
    st.chat_message("user").write(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Querying the warehouse..."):
            r = agent.ask(prompt)
        st.write(r["answer"])
        with st.expander("Tool calls"):
            st.json(r["trace"])

st.markdown('<div class="footer">Data: <a href="https://www.smard.de">Bundesnetzagentur | SMARD.de</a> (CC BY 4.0) · '
            'Weather: <a href="https://open-meteo.com">Open-Meteo.com</a> (CC BY 4.0) · '
            'Forecast: gradient-boosted trees on calendar, holidays, temperature and lagged load · '
            '<a href="https://github.com/sufyan1105/DE-power-forecast">Source on GitHub</a></div>',
            unsafe_allow_html=True)
