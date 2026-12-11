select order_id, line_number
from {{ ref('fct_order_line') }}
where shipped_quantity > quantity
   or returned_quantity > shipped_quantity
   or net_cents <> gross_cents - discount_cents
   or net_cents < 0
   or refund_cents > net_cents
