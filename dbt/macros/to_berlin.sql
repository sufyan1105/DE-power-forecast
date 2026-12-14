{# UTC timestamp -> Europe/Berlin wall-clock time, in each warehouse's own dialect. #}
{% macro to_berlin(col) %}{{ return(adapter.dispatch('to_berlin')(col)) }}{% endmacro %}

{% macro default__to_berlin(col) %}from_utc_timestamp({{ col }}, 'Europe/Berlin'){% endmacro %}

{% macro duckdb__to_berlin(col) %}(({{ col }} AT TIME ZONE 'UTC') AT TIME ZONE 'Europe/Berlin'){% endmacro %}

{# dbt names schemas <target>_<custom>; we want the custom name as-is (analytics). #}
{% macro generate_schema_name(custom_schema_name, node) %}{{ custom_schema_name or target.schema }}{% endmacro %}
