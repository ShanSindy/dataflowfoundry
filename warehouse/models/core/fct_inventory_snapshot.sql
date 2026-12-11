-- Grain: one row per date, warehouse and product: stock at the end of that UTC date.
{{ config(materialized='incremental', incremental_strategy='delete+insert',
          unique_key=['snapshot_date', 'warehouse_id', 'product_id']) }}

with snapshots as (
    select s.*, (s.snapshot_date + 1)::timestamp at time zone 'UTC' as end_of_day
    from {{ ref('stg_inventory_snapshots') }} as s
    {% if is_incremental() %}
    where s.load_seq > {{ previous_water() }}
       or s.product_id in (select n.product_id from ({{ newly_loaded('products') }}) as n)
    {% endif %}
)

select
    s.snapshot_date,
    s.warehouse_id,
    s.product_id,
    p.product_key,
    s.on_hand,
    s.on_hand = 0 as is_stockout,
    s.on_hand::bigint * p.unit_cost_cents as value_cents,
    {{ high_water() }} as load_seq
from snapshots as s
inner join {{ ref('dim_product') }} as p
    on p.product_id = s.product_id and s.end_of_day > p.valid_from and s.end_of_day <= p.valid_to
