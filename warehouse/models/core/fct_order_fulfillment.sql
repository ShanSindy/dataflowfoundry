-- Grain: one row per order. "Due" depends on the reporting date, so marts decide that.
{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='order_id') }}

with
{% if is_incremental() %}
changed as (
    {{ changed_orders() }}
    union
    {{ moved_region_orders() }}
),
{% endif %}

ordered as (
    select order_id, sum(quantity) as units from {{ current('order_items') }} as items
    group by order_id
),

shipped as (
    select i.order_id, sum(i.quantity) as units
    from {{ current('shipment_items') }} as i group by i.order_id
),

shipment_times as (
    select order_id, min(shipped_at) as first_shipped_at, max(shipped_at) as last_shipped_at
    from {{ current('shipments') }} as shipments
    group by order_id
),

joined as (
    select
        o.order_id,
        (o.ordered_at at time zone 'UTC')::date as order_date,
        o.ordered_at,
        o.promised_ship_date,
        o.warehouse_id,
        w.region_id,
        o.status = 'cancelled' as is_cancelled,
        d.units as ordered_units,
        coalesce(s.units, 0) as shipped_units,
        t.first_shipped_at,
        case
            when o.status <> 'cancelled' and coalesce(s.units, 0) >= d.units
                then t.last_shipped_at
        end as completed_at
    from {{ current('orders') }} as o
    inner join ordered as d on d.order_id = o.order_id
    inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = o.warehouse_id
    left join shipped as s on s.order_id = o.order_id
    left join shipment_times as t on t.order_id = o.order_id
    {% if is_incremental() %}
    where o.order_id in (select order_id from changed)
    {% endif %}
)

select
    *,
    round((extract(epoch from completed_at - ordered_at) / 3600)::numeric, 2) as fulfillment_hours,
    coalesce((completed_at at time zone 'UTC')::date <= promised_ship_date, false) as is_on_time,
    {{ high_water() }} as load_seq
from joined
