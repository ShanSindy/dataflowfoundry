-- Grain: one row per date, warehouse and product: stock at the end of that UTC date.
{{ config(materialized='incremental', incremental_strategy='delete+insert',
          unique_key=['snapshot_date', 'warehouse_id', 'product_id']) }}
-- depends_on: {{ ref('stg_inventory_snapshots') }}

with
{% if is_incremental() %}
-- Every key that the filter below can keep: one with a new version, or of a re-versioned product.
touched as (
    select n.snapshot_date, n.warehouse_id, n.product_id
    from ({{ newly_loaded('inventory_snapshots') }}) as n
    union
    select t.snapshot_date, t.warehouse_id, t.product_id
    from {{ source('staging', 'inventory_snapshots') }} as t
    where t.product_id in (select n.product_id from ({{ newly_loaded('products') }}) as n)
),
{% endif %}

snapshots as (
    select s.*, (s.snapshot_date + 1)::timestamp at time zone 'UTC' as end_of_day
    {% if is_incremental() %}
    -- Picking current versions for every key ever loaded, then dropping nearly all, is the
    -- alternative: a filter cannot pass through the view's DISTINCT ON. The date is part of the key,
    -- so every version of a touched record is read.
    from (
        {{ latest('inventory_snapshots', ['snapshot_date', 'warehouse_id', 'product_id'],
                  's.snapshot_date = any(array(select distinct snapshot_date from touched))') }}
    ) as s
    {% else %}
    from {{ ref('stg_inventory_snapshots') }} as s
    {% endif %}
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
