-- Grain: one row per shipment, current state.
{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='shipment_id') }}

with
{% if is_incremental() %}
changed as (
    {{ changed_orders() }}
    union
    {{ moved_region_orders() }}
),
{% endif %}

units as (
    select shipment_id, sum(quantity) as units
    from {{ current('shipment_items') }} as items group by shipment_id
)

select
    s.shipment_id,
    s.order_id,
    s.warehouse_id,
    w.region_id,
    s.carrier,
    s.shipped_at,
    (s.shipped_at at time zone 'UTC')::date as shipped_date,
    s.promised_delivery_date,
    s.delivered_at,
    (s.delivered_at at time zone 'UTC')::date as delivered_date,
    s.delivered_at is not null as is_delivered,
    coalesce((s.delivered_at at time zone 'UTC')::date > s.promised_delivery_date, false) as is_late,
    round((extract(epoch from s.delivered_at - s.shipped_at) / 3600)::numeric, 2) as transit_hours,
    coalesce(u.units, 0) as units,
    {{ high_water() }} as load_seq
from {{ current('shipments') }} as s
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = s.warehouse_id
left join units as u on u.shipment_id = s.shipment_id
{% if is_incremental() %}
where s.order_id in (select order_id from changed)
{% endif %}
