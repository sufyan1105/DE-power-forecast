"""Warehouse access: DuckDB locally, Databricks in prod. Pick with WAREHOUSE=duckdb|databricks."""
import os

import pandas as pd

WAREHOUSE = os.getenv("WAREHOUSE", "duckdb")
DUCKDB_PATH = os.getenv("DUCKDB_PATH", "data/warehouse.duckdb")

RAW_TABLES = {
    "raw.smard": "ts_utc TIMESTAMP, series STRING, value_mwh DOUBLE, loaded_at TIMESTAMP",
    "raw.weather": "ts_utc TIMESTAMP, city STRING, temperature_c DOUBLE, loaded_at TIMESTAMP",
    "raw.forecasts": "ts_utc TIMESTAMP, forecast_mwh DOUBLE, baseline_mwh DOUBLE, "
                     "model STRING, created_at TIMESTAMP",
}


def connect(read_only=False):
    if WAREHOUSE == "databricks":
        from databricks import sql
        return sql.connect(
            server_hostname=os.environ["DATABRICKS_HOST"].removeprefix("https://"),
            http_path=os.environ["DATABRICKS_HTTP_PATH"],
            access_token=os.environ["DATABRICKS_TOKEN"],
            catalog=os.getenv("DATABRICKS_CATALOG", "workspace"),
            # All timestamps are stored as UTC wall-clock time; pin the session so nothing shifts them.
            session_configuration={"TIMEZONE": "UTC"},
        )
    import duckdb
    if read_only:
        # Trust boundary for the agent: no writes, and no reading files from disk or the web.
        return duckdb.connect(DUCKDB_PATH, read_only=True,
                              config={"enable_external_access": False})
    os.makedirs(os.path.dirname(DUCKDB_PATH) or ".", exist_ok=True)
    return duckdb.connect(DUCKDB_PATH)


def query(sql, read_only=True) -> pd.DataFrame:
    con = connect(read_only=read_only)
    try:
        cur = con.cursor()
        cur.execute(sql)
        cols = [d[0] for d in cur.description]
        df = pd.DataFrame(cur.fetchall(), columns=cols)
        # Databricks returns tz-aware UTC timestamps, DuckDB naive ones: make both naive UTC.
        for c in df.columns:
            if isinstance(df[c].dtype, pd.DatetimeTZDtype):
                df[c] = df[c].dt.tz_convert("UTC").dt.tz_localize(None)
        return df
    finally:
        con.close()


def ensure_tables():
    con = connect()
    try:
        cur = con.cursor()
        cur.execute("CREATE SCHEMA IF NOT EXISTS raw")
        for name, cols in RAW_TABLES.items():
            if WAREHOUSE == "duckdb":
                cols = cols.replace("STRING", "VARCHAR")
            cur.execute(f"CREATE TABLE IF NOT EXISTS {name} ({cols})")
    finally:
        con.close()


def _lit(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "NULL"
    if isinstance(v, pd.Timestamp):
        return f"TIMESTAMP '{v:%Y-%m-%d %H:%M:%S}'"
    if isinstance(v, str):
        return "'" + v.replace("'", "''") + "'"
    return repr(float(v))


def replace_range(table, df, key=None):
    """Idempotent upsert: delete the ts_utc range (per key value) that df covers, then insert df.

    ponytail: delete+insert is not atomic; a crash between the two leaves a gap that the
    next daily run refills. Switch to MERGE if that ever matters.
    """
    if df.empty:
        return 0
    con = connect()
    try:
        cur = con.cursor()
        lo, hi = df.ts_utc.min(), df.ts_utc.max()
        where = f"ts_utc BETWEEN {_lit(lo)} AND {_lit(hi)}"
        if key:
            where += f" AND {key} IN ({', '.join(_lit(k) for k in df[key].unique())})"
        cur.execute(f"DELETE FROM {table} WHERE {where}")
        if WAREHOUSE == "duckdb":
            cur.register("df_in", df)
            cur.execute(f"INSERT INTO {table} ({', '.join(df.columns)}) SELECT * FROM df_in")
        else:
            rows = df.itertuples(index=False)
            batch = []
            for r in rows:
                batch.append("(" + ", ".join(_lit(v) for v in r) + ")")
                if len(batch) == 5000:
                    cur.execute(f"INSERT INTO {table} VALUES {', '.join(batch)}")
                    batch = []
            if batch:
                cur.execute(f"INSERT INTO {table} VALUES {', '.join(batch)}")
        return len(df)
    finally:
        con.close()
