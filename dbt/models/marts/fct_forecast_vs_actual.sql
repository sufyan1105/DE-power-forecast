{{ config(materialized='view') }}
-- Every forecast we made, with the actual load once SMARD publishes it.
select
    f.ts_utc,
    {{ to_berlin('f.ts_utc') }} as ts_berlin,
    f.forecast_mwh,
    f.baseline_mwh,
    h.load_mwh as actual_mwh,
    abs(f.forecast_mwh - h.load_mwh) as abs_error_mwh,
    abs(f.baseline_mwh - h.load_mwh) as baseline_abs_error_mwh,
    f.model,
    f.created_at
from {{ ref('stg_forecasts') }} f
left join {{ ref('fct_power_hourly') }} h on h.ts_utc = f.ts_utc
