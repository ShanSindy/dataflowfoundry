-- Every current line reaches the fact, and every current inbound item with a header reaches its.
select 'order line' as record, po_id as id, line_number
from {{ ref('stg_purchase_order_lines') }} as l
where not exists (
    select from {{ ref('fct_purchase_order_line') }} as f
    where f.po_id = l.po_id and f.line_number = l.line_number
)
union all
select 'inbound item', inbound_id, line_number
from {{ ref('stg_inbound_shipment_items') }} as i
where not exists (
    select from {{ ref('fct_receipt_line') }} as f
    where f.inbound_id = i.inbound_id and f.line_number = i.line_number
)
