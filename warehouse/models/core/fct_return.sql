-- Grain: one row per return.
-- depends_on: {{ ref('stg_order_items') }}
-- depends_on: {{ ref('stg_orders') }}
-- depends_on: {{ ref('dim_warehouse') }}
{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='return_id') }}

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

lines as (
    select order_id, line_number, order_date, warehouse_id, region_id, product_id, product_key
    from {{ ref('fct_order_line') }}
)

select
    r.return_id,
    r.order_id,
    r.line_number,
    l.product_id,
    l.product_key,
    l.warehouse_id,
    l.region_id,
    l.order_date,
    (r.returned_at at time zone 'UTC')::date as returned_date,
    r.quantity,
    r.refund_amount_cents as refund_cents,
    r.reason,
    {{ high_water() }} as load_seq
from {{ current('returns') }} as r
inner join lines as l on l.order_id = r.order_id and l.line_number = r.line_number
{% if is_incremental() %}
where r.order_id in (select order_id from changed)
{% endif %}
