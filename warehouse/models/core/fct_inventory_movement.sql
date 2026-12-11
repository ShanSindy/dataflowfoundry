-- Grain: one row per stock movement.
{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='movement_id') }}

select
    m.movement_id,
    (m.occurred_at at time zone 'UTC')::date as occurred_date,
    m.occurred_at,
    m.warehouse_id,
    m.product_id,
    m.movement_type,
    m.quantity,
    {{ high_water() }} as load_seq
from {{ ref('stg_inventory_movements') }} as m
{% if is_incremental() %}
where m.load_seq > {{ previous_water() }}
{% endif %}
