select
    cast(ts_utc as timestamp) as ts_utc,
    series,
    cast(value_mwh as double) as value_mwh
from {{ source('raw', 'smard') }}
where value_mwh is not null
