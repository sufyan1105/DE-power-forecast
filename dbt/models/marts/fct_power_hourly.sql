-- One row per hour: demand, generation by source, temperature. Stored in UTC; Berlin time for reading.
with p as (
    select
        ts_utc,
        max(case when series = 'load' then value_mwh end) as load_mwh,
        max(case when series = 'residual_load' then value_mwh end) as residual_load_mwh,
        max(case when series = 'wind_onshore' then value_mwh end) as wind_onshore_mwh,
        max(case when series = 'wind_offshore' then value_mwh end) as wind_offshore_mwh,
        max(case when series = 'solar' then value_mwh end) as solar_mwh,
        max(case when series = 'biomass' then value_mwh end) as biomass_mwh,
        max(case when series = 'hydro' then value_mwh end) as hydro_mwh,
        max(case when series = 'other_renewables' then value_mwh end) as other_renewables_mwh,
        max(case when series = 'lignite' then value_mwh end) as lignite_mwh,
        max(case when series = 'hard_coal' then value_mwh end) as hard_coal_mwh,
        max(case when series = 'gas' then value_mwh end) as gas_mwh,
        max(case when series = 'pumped_storage' then value_mwh end) as pumped_storage_mwh,
        max(case when series = 'other_conventional' then value_mwh end) as other_conventional_mwh
    from {{ ref('stg_smard') }}
    group by ts_utc
),

g as (
    select
        *,
        coalesce(wind_onshore_mwh, 0) + coalesce(wind_offshore_mwh, 0) + coalesce(solar_mwh, 0)
          + coalesce(biomass_mwh, 0) + coalesce(hydro_mwh, 0) + coalesce(other_renewables_mwh, 0)
          as renewable_mwh,
        coalesce(lignite_mwh, 0) + coalesce(hard_coal_mwh, 0) + coalesce(gas_mwh, 0)
          + coalesce(pumped_storage_mwh, 0) + coalesce(other_conventional_mwh, 0)
          as conventional_mwh
    from p
)

select
    g.ts_utc,
    {{ to_berlin('g.ts_utc') }} as ts_berlin,
    g.load_mwh,
    g.residual_load_mwh,
    g.wind_onshore_mwh,
    g.wind_offshore_mwh,
    g.solar_mwh,
    g.biomass_mwh,
    g.hydro_mwh,
    g.other_renewables_mwh,
    g.lignite_mwh,
    g.hard_coal_mwh,
    g.gas_mwh,
    g.pumped_storage_mwh,
    g.other_conventional_mwh,
    g.renewable_mwh,
    g.conventional_mwh,
    g.renewable_mwh + g.conventional_mwh as generation_mwh,
    g.renewable_mwh / nullif(g.renewable_mwh + g.conventional_mwh, 0) as renewable_share,
    w.temp_c
from g
left join {{ ref('stg_weather') }} w on w.ts_utc = g.ts_utc
where g.load_mwh is not null
