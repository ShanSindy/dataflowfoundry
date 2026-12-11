-- Grain: date and warehouse. COGS is the cost of units shipped that day, at order-time cost.
with stock as (
    select
        snapshot_date as day, warehouse_id,
        count(*) as products,
        count(*) filter (where is_stockout) as products_out_of_stock,
        sum(on_hand) as units_on_hand,
        sum(value_cents) as inventory_value_cents
    from {{ ref('fct_inventory_snapshot') }}
    group by 1, 2
),

cogs as (
    select
        s.shipped_date as day, s.warehouse_id,
        sum(i.quantity::bigint * l.unit_cost_cents) as cogs_cents
    from {{ ref('stg_shipment_items') }} as i
    inner join {{ ref('fct_shipment') }} as s on s.shipment_id = i.shipment_id
    inner join {{ ref('fct_order_line') }} as l
        on l.order_id = i.order_id and l.line_number = i.line_number
    group by 1, 2
)

select
    t.day as snapshot_date,
    t.warehouse_id,
    w.warehouse_name,
    w.region_name,
    t.products,
    t.products_out_of_stock,
    t.units_on_hand,
    t.inventory_value_cents,
    coalesce(c.cogs_cents, 0) as cogs_cents
from stock as t
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = t.warehouse_id
left join cogs as c on c.day = t.day and c.warehouse_id = t.warehouse_id
