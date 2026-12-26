-- Grain: one row per order line, current state.
{{ config(materialized='incremental', incremental_strategy='delete+insert',
          unique_key=['order_id', 'line_number']) }}

with
{% if is_incremental() %}
changed as (
    {{ changed_orders() }}
    union
    {{ restated_orders() }}
    union
    {{ moved_region_orders() }}
),
{% endif %}

shipped as (
    select order_id, line_number, sum(quantity) as quantity
    from {{ current('shipment_items') }} as items
    group by order_id, line_number
),

returned as (
    select order_id, line_number, sum(quantity) as quantity, sum(refund_amount_cents) as cents
    from {{ current('returns') }} as returns
    group by order_id, line_number
)

select
    i.order_id,
    i.line_number,
    (o.ordered_at at time zone 'UTC')::date as order_date,
    o.ordered_at,
    o.customer_id,
    o.warehouse_id,
    w.region_id,
    i.product_id,
    p.product_key,
    o.status as order_status,
    o.status = 'cancelled' as is_cancelled,
    i.quantity,
    i.unit_price_cents,
    i.unit_price_cents * i.quantity as gross_cents,
    i.discount_amount_cents as discount_cents,
    i.unit_price_cents * i.quantity - i.discount_amount_cents as net_cents,
    p.unit_cost_cents,
    coalesce(s.quantity, 0) as shipped_quantity,
    coalesce(s.quantity, 0) * p.unit_cost_cents as cogs_cents,
    coalesce(r.quantity, 0) as returned_quantity,
    coalesce(r.cents, 0) as refund_cents,
    {{ high_water() }} as load_seq
from {{ current('order_items') }} as i
inner join {{ current('orders') }} as o on o.order_id = i.order_id
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = o.warehouse_id
inner join {{ ref('dim_product') }} as p
    on p.product_id = i.product_id and o.ordered_at >= p.valid_from and o.ordered_at < p.valid_to
left join shipped as s on s.order_id = i.order_id and s.line_number = i.line_number
left join returned as r on r.order_id = i.order_id and r.line_number = i.line_number
{% if is_incremental() %}
where i.order_id in (select order_id from changed)
{% endif %}
