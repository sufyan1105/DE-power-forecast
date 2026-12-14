-- One national temperature per hour: the mean of the cities we pull.
select
    cast(ts_utc as timestamp) as ts_utc,
    avg(temperature_c) as temp_c,
    count(*) as n_cities
from {{ source('raw', 'weather') }}
where temperature_c is not null
group by 1
