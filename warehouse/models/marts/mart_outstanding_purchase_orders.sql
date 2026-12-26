-- Grain: one row per purchase order line still awaiting goods.
with as_of as (
    select max(business_date) as day from {{ source('ops', 'delivery') }} where state = 'loaded'
)

select
    f.po_id,
    f.line_number,
    f.supplier_id,
    s.supplier_name,
    f.warehouse_id,
    w.warehouse_name,
    p.product_name,
    f.ordered_date,
    f.original_expected_date,
    f.current_expected_date,
    f.expected_revisions,
    f.outstanding_quantity,
    f.unconfirmed_quantity,
    greatest(a.day - f.original_expected_date, 0) as days_overdue
from {{ ref('fct_purchase_order_line') }} as f
inner join {{ ref('dim_supplier') }} as s on s.supplier_id = f.supplier_id
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = f.warehouse_id
inner join {{ ref('dim_product') }} as p on p.product_key = f.product_key
cross join as_of as a
where f.outstanding_quantity > 0
