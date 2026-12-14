-- One row per complete Berlin calendar day (23 or 25 hours on DST change days).
-- Partial days (today, the first backfilled day) are left out; with the no-missing-hours test,
-- 00:00..23:00 present means the day is complete.
select
    cast(ts_berlin as date) as day,
    count(*) as hours,
    sum(load_mwh) as load_mwh,
    max(load_mwh) as peak_load_mwh,
    min(load_mwh) as min_load_mwh,
    sum(renewable_mwh) as renewable_mwh,
    sum(conventional_mwh) as conventional_mwh,
    sum(wind_onshore_mwh) + sum(wind_offshore_mwh) as wind_mwh,
    sum(solar_mwh) as solar_mwh,
    sum(renewable_mwh) / nullif(sum(generation_mwh), 0) as renewable_share,
    avg(temp_c) as avg_temp_c
from {{ ref('fct_power_hourly') }}
group by 1
having min(hour(ts_berlin)) = 0 and max(hour(ts_berlin)) = 23
