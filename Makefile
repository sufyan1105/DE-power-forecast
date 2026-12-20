# Run everything from the repo root. `set -a; source .env` first if you use Databricks.
DBT = uv run dbt --project-dir dbt --profiles-dir dbt

backfill:          ## first run: ~3 years of history
	uv run python -m powercast.ingest --days 1100
	$(DBT) build

daily:             ## what the scheduled job runs
	uv run python -m powercast.ingest
	$(DBT) build
	uv run python -m powercast.forecast
	$(DBT) build --select fct_forecast_vs_actual+

backtest:
	uv run python -m powercast.forecast --backtest

test:
	uv run pytest -q

app:
	uv run uvicorn app:app --reload --port 8000

mcp:
	uv run python -m powercast.mcp_server

eval:
	uv run python eval/run_eval.py

.PHONY: backfill daily backtest test app mcp eval eval-lisa

eval-lisa:         ## same eval on the university LLM; key stays in apikey.env (git-ignored)
	set -a; . ./apikey.env; set +a; uv run python eval/run_eval.py
