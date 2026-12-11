-- Grain: date, region, category. Sales by order date; refunds by return date.
with sales as (
    select
        l.order_date as sales_date, l.region_id, p.category_id,
        sum(l.quantity) as units, sum(l.gross_cents) as gross_cents,
        sum(l.discount_cents) as discount_cents, sum(l.net_cents) as net_sales_cents
    from {{ ref('fct_order_line') }} as l
    inner join {{ ref('dim_product') }} as p on p.product_key = l.product_key
    where not l.is_cancelled
    group by 1, 2, 3
),

refunds as (
    select
        r.returned_date as sales_date, r.region_id, p.category_id,
        sum(r.refund_cents) as refund_cents
    from {{ ref('fct_return') }} as r
    inner join {{ ref('dim_product') }} as p on p.product_key = r.product_key
    group by 1, 2, 3
),

combined as (
    select
        sales_date, region_id, category_id,
        coalesce(s.units, 0) as units,
        coalesce(s.gross_cents, 0) as gross_cents,
        coalesce(s.discount_cents, 0) as discount_cents,
        coalesce(s.net_sales_cents, 0) as net_sales_cents,
        coalesce(f.refund_cents, 0) as refund_cents
    from sales as s
    full outer join refunds as f using (sales_date, region_id, category_id)
)

select
    c.*,
    g.region_name,
    k.category_name,
    c.net_sales_cents - c.refund_cents as net_revenue_cents
from combined as c
inner join {{ ref('stg_categories') }} as k on k.category_id = c.category_id
inner join {{ ref('stg_regions') }} as g on g.region_id = c.region_id
