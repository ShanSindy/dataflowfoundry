with facts as (
    select coalesce(sum(net_cents), 0) as cents from {{ ref('fct_order_line') }}
    where not is_cancelled
),

sales as (select coalesce(sum(net_sales_cents), 0) as cents from {{ ref('mart_daily_sales') }}),

orders as (select coalesce(sum(net_sales_cents), 0) as cents from {{ ref('mart_daily_orders') }})

select facts.cents as fact_cents
from facts, sales, orders
where facts.cents <> sales.cents or facts.cents <> orders.cents
