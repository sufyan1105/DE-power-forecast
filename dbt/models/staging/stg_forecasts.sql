select
    cast(ts_utc as timestamp) as ts_utc,
    forecast_mwh,
    baseline_mwh,
    model,
    created_at
from {{ source('raw', 'forecasts') }}
