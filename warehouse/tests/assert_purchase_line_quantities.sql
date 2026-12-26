-- Every committed unit is received, awaited, short, or belongs to a cancelled order.
select po_id, line_number
from {{ ref('fct_purchase_order_line') }}
where po_status <> 'cancelled'
    and committed_quantity
        <> least(received_quantity, committed_quantity) + outstanding_quantity + short_quantity
