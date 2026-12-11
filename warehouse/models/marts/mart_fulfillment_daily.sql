-- Grain: order date and warehouse. An order is due once its promised ship date has been reported.
with as_of as (
    select max(business_date) as day from {{ source('ops', 'delivery') }} where state = 'loaded'
)

select
    f.order_date,
    f.warehouse_id,
    w.warehouse_name,
    w.region_name,
    count(*) filter (where not f.is_cancelled) as orders,
    count(*) filter (where f.is_cancelled) as orders_cancelled,
    count(f.completed_at) as orders_completed,
    coalesce(sum(f.fulfillment_hours), 0) as fulfillment_hours_total,
    count(*) filter (where not f.is_cancelled and f.promised_ship_date <= a.day) as orders_due,
    count(*) filter (where f.is_on_time and f.promised_ship_date <= a.day) as orders_due_on_time
from {{ ref('fct_order_fulfillment') }} as f
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = f.warehouse_id
cross join as_of as a
group by 1, 2, 3, 4
