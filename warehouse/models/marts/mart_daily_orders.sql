-- Grain: order date and region. Order counts are not additive across categories, so they live here.
select
    l.order_date,
    l.region_id,
    w.region_name,
    count(distinct l.order_id) as orders,
    sum(l.quantity) as units,
    sum(l.net_cents) as net_sales_cents
from {{ ref('fct_order_line') }} as l
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = l.warehouse_id
where not l.is_cancelled
group by 1, 2, 3
