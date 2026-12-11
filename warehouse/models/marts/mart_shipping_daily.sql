-- Grain: shipped date, region and carrier.
with as_of as (
    select max(business_date) as day from {{ source('ops', 'delivery') }} where state = 'loaded'
)

select
    s.shipped_date,
    s.region_id,
    w.region_name,
    s.carrier,
    count(*) as shipments,
    count(*) filter (where s.is_delivered) as shipments_delivered,
    count(*) filter (where s.is_late) as shipments_late,
    count(*) filter (where not s.is_delivered and s.promised_delivery_date < a.day)
        as shipments_overdue,
    coalesce(sum(s.transit_hours), 0) as transit_hours_total
from {{ ref('fct_shipment') }} as s
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = s.warehouse_id
cross join as_of as a
group by 1, 2, 3, 4
