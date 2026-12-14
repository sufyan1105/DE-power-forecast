-- German grid load sits roughly between 30 and 85 GW; anything outside is a data error.
select ts_utc, load_mwh
from {{ ref('fct_power_hourly') }}
where load_mwh < 25000 or load_mwh > 90000
