-- Grain: received date, receiving warehouse and supplier. Confirmed receipts only.
select
    r.received_date,
    r.warehouse_id,
    w.warehouse_name,
    r.supplier_id,
    s.supplier_name,
    count(*) as receipt_lines,
    sum(r.quantity) as units_received,
    coalesce(sum(r.quantity) filter (where r.warehouse_id <> r.ordered_warehouse_id), 0)
        as units_at_another_warehouse,
    sum(r.received_date - r.ordered_date) as lead_days,
    count(*) filter (where r.received_date > r.original_expected_date) as receipt_lines_late
from {{ ref('fct_receipt_line') }} as r
inner join {{ ref('dim_supplier') }} as s on s.supplier_id = r.supplier_id
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = r.warehouse_id
where r.received_date is not null
group by 1, 2, 3, 4, 5
