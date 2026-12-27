with facts as (
    select coalesce(sum(received_quantity), 0) as received from {{ ref('fct_purchase_order_line') }}
),

performance as (
    select coalesce(sum(received_quantity), 0) as received
    from {{ ref('mart_supplier_performance') }}
),

receiving as (
    select coalesce(sum(units_received), 0) as received from {{ ref('mart_receiving_daily') }}
)

select facts.received as fact_units
from facts, performance, receiving
where facts.received <> performance.received or facts.received <> receiving.received
