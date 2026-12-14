-- Fails for every hour where the previous row is not exactly one hour earlier.
-- Checked in UTC, so DST days need no special case.
select ts_utc, prev_ts
from (
    select ts_utc, lag(ts_utc) over (order by ts_utc) as prev_ts
    from {{ ref('fct_power_hourly') }}
) t
where prev_ts is not null
  and ts_utc <> {{ dbt.dateadd('hour', 1, 'prev_ts') }}
