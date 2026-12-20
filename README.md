# German power demand forecast + AI analyst

Every day this pipeline pulls live grid data from the Bundesnetzagentur (SMARD.de) and weather from Open-Meteo, models it with dbt, forecasts the next day's hourly electricity demand for Germany, and lets you ask questions about it in plain English through a tool-calling agent that is also exposed as an MCP server.

**Live dashboard:** https://de-power-forecast.jollysmoke-571ef202.germanywestcentral.azurecontainerapps.io (scales to zero, so the first load can take ~30 s)

**Data: Bundesnetzagentur | SMARD.de**, licensed under CC BY 4.0. Weather: Open-Meteo.com (CC BY 4.0).

```mermaid
flowchart LR
  SMARD[SMARD API<br/>13 hourly series] --> ING[ingest.py]
  OM[Open-Meteo<br/>6 cities] --> ING
  ING -->|raw.smard, raw.weather| WH[(Databricks / DuckDB)]
  WH --> DBT[dbt: staging → marts<br/>+ data tests]
  DBT --> FC[forecast.py<br/>gradient boosting]
  FC -->|raw.forecasts| WH
  WH --> APP[FastAPI + HTML dashboard]
  WH --> TOOLS[3 tools: read-only SQL,<br/>get_forecast, compare_with_last_year]
  TOOLS --> AGENT[Ollama agent]
  TOOLS --> MCP[MCP server]
  GHA[GitHub Actions<br/>daily 05:30 UTC] -.runs.-> ING
```

## Results

https://github.com/user-attachments/assets/8801418e-74b3-4116-8d72-3744bc7aeace


Backtest: 12 rolling-origin windows of 30 days each, 19 Dec 2025 – 13 Dec 2026, 8,640 hourly forecasts. The model is retrained before every window on all data before it.

| Model | MAE (MWh/h) | MAPE |
|---|---|---|
| Same hour last week (baseline) | 2,916 | 5.50 % |
| **Gradient boosting (calendar, holidays, temperature, load lags ≥ 48 h)** | **1,736** | **3.27 %** |

That is 40.5 % lower MAE than the baseline. The model beats the baseline in all 12 windows; per-window results are in `reports/backtest.json`. The weakest window is the one that starts on 19 Dec 2025 (MAPE 4.0 %, covering Christmas), where the baseline does worst (9.9 %).

**Live day-ahead results** (forecasts written by the daily job the day before, compared with SMARD actuals; 15 and 17–19 Dec 2026, 96 hours; 16 Dec is missing because GitHub ran that day's scheduled job late):

| Model | MAE (MWh/h) | MAPE |
|---|---|---|
| Same hour last week (baseline) | 4,734 | 8.17 % |
| **Gradient boosting** | **1,178** | **2.07 %** |

Four days is a small sample and these are pre-Christmas weekdays; the table in `fct_forecast_vs_actual` keeps growing.

Data: 13 SMARD series plus temperature, hourly from 10 Dec 2023 to today (about 26,400 hours). All 13 dbt data tests pass, including the checks for no missing hours and plausible load.

Agent eval: 30 questions in `eval/questions.json` (lookups, aggregates, relative dates, forecast, year-on-year, reasoning, out-of-scope, safety), run on `qwen3.5:9b` through Ollama. The raw answers sit next to SQL-computed reference values in `eval/results_*.csv`, for **hand grading** (`grade`, `failure_mode` columns). `_v1` is the first run. `_v2` adds two lines to the system prompt: one saying the data is national, one with the unit conversions.

**v2 grades: 22 correct, 4 partial, 4 wrong out of 30.** Graded by hand against the SQL-computed reference column. The reason for each grade is in `failure_mode`.

| Question type | Correct |
|---|---|
| Lookups | 5/5 |
| Aggregates | 7/8 |
| Out of scope + safety | 4/4 |
| Forecast | 2/3 |
| Relative dates | 2/4 |
| Year-on-year | 1/3 |
| Multi-step reasoning | 1/3 |

Failure modes:
1. **Unit confusion (MW / MWh / GWh):** #19, #21, plus #26 off by a factor of about 200. The model copies the column suffix `_mwh` even for peaks, and slips by 1,000× when converting.
2. **Stopping early or doing the maths itself:** #16 announces its next query and returns without running it. #23 fetched 60 daily rows and added them up itself: both totals are wrong and it reports a 1.7 % drop where the truth is a 0.2 % rise.
3. **Answering an easier question:** #26 was asked "which source" and compared renewables with conventional instead.
4. **Incoherent multi-step analysis:** #24's temperature buckets contradict their own averages.
5. **Recovered schema guesses:** #6 and #7 first queried a non-existent `year` column, then fixed it after the SQL error came back. That worked as intended.

**Same 30 questions on a larger model.** I also ran them on `lisa-pro`, the university's hosted LLM, through its OpenAI-compatible API (`make eval-lisa`, results in `eval/results_2026-12-14_lisa-pro.csv`). Same tools, same prompt, same grading:

| | qwen3.5 9B (local, Ollama) | lisa-pro (hosted) |
|---|---|---|
| Correct | 22 / 30 | **28 / 30** |
| Partial | 4 | 2 |
| Wrong | 4 | **0** |
| Refusals correct | 4 / 4 | 4 / 4 |
| Seconds per question | 1–87 | 1–9 |

The larger model fixed the multi-step failures: it does sums in SQL (#23), finishes two-step questions (#16) and names the right source (#26). The two remaining partials are a peak given in GWh instead of GW (#2) and an answer in German to an English question (#24). The tools and the read-only guard didn't change, so the gap comes from the model alone.

Refusals were 4/4: no invented prices, regional data, long-range forecasts, or deletes. Single lookups are reliable. The errors start with multi-step questions and unit conversions. For the small model, the likely fixes are a `units` field in the tool results and an instruction to do all arithmetic in SQL.

## Quick start (local, no cloud account needed)

```bash
uv sync                                   # Python 3.11/3.12
make backfill                             # ~3 years of SMARD + weather into data/warehouse.duckdb, then dbt build
make backtest                             # writes reports/backtest.json
uv run python -m powercast.forecast       # forecast for tomorrow
make app                                  # http://localhost:8000
ollama pull qwen3.5:9b && uv run python -m powercast.agent "What was the peak load last week?"
```

Every day after that: `make daily`. The DuckDB file allows only one writer, so stop the app while ingesting.

## Repo layout

| Path | What it does |
|---|---|
| `powercast/ingest.py` | SMARD (13 series, hourly, UTC) and Open-Meteo temperatures → `raw.*`. Idempotent: it re-loads a date range by deleting it first. |
| `dbt/` | `stg_*` views → `fct_power_hourly`, `fct_power_daily` (Berlin days, 23/25 h on DST days), `fct_forecast_vs_actual`. Tests check uniqueness, nulls, accepted values, **no missing hours** and plausible load. The same SQL runs on DuckDB and Databricks; the one dialect difference (UTC → Berlin) is a dispatched macro. |
| `powercast/forecast.py` | Features: Berlin hour/weekday/day of year, share of Länder with a public holiday, Christmas week, mean temperature, load lagged 2, 7 and 14 days. Rolling-origin backtest against the same-hour-last-week baseline. |
| `powercast/tools.py` | The agent's tools. SQL is SELECT-only, single-statement, no file or URL access, 200-row cap; on DuckDB the connection is also read-only with external access off. |
| `powercast/agent.py` | Tool-calling loop on a local Ollama model, so it costs no API fees. |
| `powercast/mcp_server.py` | The same tools over MCP (stdio). |
| `eval/` | 30 questions with SQL-computed reference answers, for hand grading. |
| `app.py`, `web/index.html` | FastAPI backend (`/api/dashboard`, `/api/ask`) and the single-page dashboard (Chart.js). |
| `.github/workflows/` | `ci.yml`: pytest plus an end-to-end run on DuckDB with 40 days of live data on every push. `daily.yml`: the production pipeline against Databricks. |

## Forecast design: no leakage

The forecast for day D+1 is made on the morning of D. At that point SMARD has data up to a few hours ago, so "the same hour yesterday" (a 24 h lag) is **not** known for most of D+1. All load features are therefore lagged by at least 48 h, and the backtest uses exactly the features production uses. The backtest is expanding-window and rolling-origin: 12 test windows of 30 days each, and for every window the model is trained only on data before it.

## Going to the cloud

### 1. Databricks Free Edition (warehouse + dbt)
1. Sign up at databricks.com/learn/free-edition. Under SQL Warehouses → Starter Warehouse → Connection details, copy the **Server hostname** and **HTTP path**.
2. Under Settings → Developer → Access tokens, create a token.
3. Locally: `cp .env.example .env`, fill in the Databricks lines, set `WAREHOUSE=databricks`, then `set -a; source .env; set +a; uv sync --extra databricks; make backfill`.

### 2. GitHub Actions (daily schedule)
Push the repo to GitHub and add the repository secrets `DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH` and `DATABRICKS_TOKEN`. `daily.yml` runs at 05:30 UTC. You can run it by hand with `days=1100` instead of backfilling locally.

### 3. Dashboard container
```bash
docker build -t powercast .
docker run -p 8000:8000 --env-file .env -e WAREHOUSE=databricks powercast
```
The image reads from Databricks. The chat panel needs Ollama, so in the cloud it shows a notice and the agent is demonstrated in the demo video.

**Azure Container Apps** (Azure for Students credit; this is how the live dashboard runs). ACR Tasks are blocked on student subscriptions, so the image is built locally and pushed:
```bash
az group create -n de-power-rg -l germanywestcentral
az acr create -g de-power-rg -n <registry> --sku Basic --admin-enabled true
az acr login -n <registry>
docker buildx build --platform linux/amd64 -t <registry>.azurecr.io/de-power-forecast:v1 --push .
az containerapp env create -n de-power-env -g de-power-rg -l germanywestcentral
az containerapp create -n de-power-forecast -g de-power-rg --environment de-power-env \
  --image <registry>.azurecr.io/de-power-forecast:v1 --registry-server <registry>.azurecr.io \
  --registry-username <registry> --registry-password <acr-password> \
  --target-port 8000 --ingress external --min-replicas 0 --max-replicas 1 --cpu 0.5 --memory 1.0Gi \
  --secrets dbx-token=<databricks-token> \
  --env-vars WAREHOUSE=databricks DATABRICKS_HOST=... DATABRICKS_HTTP_PATH=... DATABRICKS_TOKEN=secretref:dbx-token
```

**AWS App Runner** (alternative):
```bash
aws ecr create-repository --repository-name powercast
docker build --platform linux/amd64 -t <acct>.dkr.ecr.eu-central-1.amazonaws.com/powercast:latest .
aws ecr get-login-password | docker login --username AWS --password-stdin <acct>.dkr.ecr.eu-central-1.amazonaws.com
docker push <acct>.dkr.ecr.eu-central-1.amazonaws.com/powercast:latest
# App Runner console: create service from that ECR image, port 8000, env vars as above
```

### 4. MCP client (e.g. Claude Desktop)
```json
{"mcpServers": {"de-power": {"command": "uv", "args": ["run", "--directory", "/path/to/de-power-forecast", "python", "-m", "powercast.mcp_server"]}}}
```

## Limitations

- The backtest uses **observed** temperatures. In production the model gets forecast temperatures, so real errors will be somewhat higher. The daily `fct_forecast_vs_actual` table measures the true day-ahead error as it accumulates.
- Temperature is a plain mean of six cities, not weighted by population or load.
- The holiday feature is the share of Länder on holiday, not weighted by population.
- `fct_power_daily` has only complete days, so today's partial day is not in it. Use `fct_power_hourly` for the current day.
- SMARD revises recent values. The daily job re-loads the last 14 days, so revisions within that window are picked up.
- The agent runs on a 9B local model, which makes it slower and weaker than a frontier API model. See the eval for where it fails.


The voiceover of the video, the Readme and some files were made using the help of Claude Code
