-- Grain: order month and product. Returns are attributed to the month of the order (cohort).
select
    date_trunc('month', l.order_date)::date as order_month,
    l.product_id,
    p.product_name,
    p.category_name,
    sum(l.quantity) as units,
    sum(l.net_cents) as net_sales_cents,
    sum(l.shipped_quantity) as shipped_units,
    sum(l.returned_quantity) as returned_units,
    sum(l.refund_cents) as refund_cents
from {{ ref('fct_order_line') }} as l
inner join {{ ref('dim_product') }} as p on p.product_id = l.product_id and p.is_current
where not l.is_cancelled
group by 1, 2, 3, 4
