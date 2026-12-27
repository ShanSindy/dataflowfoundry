-- Grain: one row per purchase order line or inbound item and kind of exception. These are real
-- events in the business, or disagreements in the source, that stay visible rather than being
-- corrected. Rows that break the contract are quarantined at load and appear in data quality.
with as_of as (
    {{ purchasing_as_of() }}
),

lines as (
    select f.*, a.day as as_of
    from {{ ref('fct_purchase_order_line') }} as f
    cross join as_of as a
),

found as (
    select 'over_received' as exception, po_id, line_number, supplier_id, warehouse_id,
        last_received_date as event_date, over_quantity as quantity
    from lines where over_quantity > 0 and line_state <> 'cancelled'
    union all
    select 'received_on_cancelled_line', po_id, line_number, supplier_id, warehouse_id,
        last_received_date, received_quantity
    from lines where line_state = 'cancelled' and received_quantity > 0
    union all
    select 'closed_short', po_id, line_number, supplier_id, warehouse_id,
        original_expected_date, short_quantity
    from lines where short_quantity > 0
    union all
    select 'overdue_open', po_id, line_number, supplier_id, warehouse_id,
        original_expected_date, outstanding_quantity
    from lines where outstanding_quantity > 0 and original_expected_date < as_of
    union all
    select 'receipt_unconfirmed', po_id, line_number, supplier_id, warehouse_id,
        dispatched_date, quantity
    from {{ ref('fct_receipt_line') }} cross join as_of
    where received_date is null and original_expected_date < as_of.day
    union all
    select 'received_before_ordered', po_id, line_number, supplier_id, warehouse_id,
        received_date, quantity
    from {{ ref('fct_receipt_line') }} where received_date < ordered_date
    union all
    select 'received_at_another_warehouse', po_id, line_number, supplier_id, warehouse_id,
        received_date, quantity
    from {{ ref('fct_receipt_line') }}
    where received_date is not null and warehouse_id <> ordered_warehouse_id
    union all
    select 'shipment_names_another_order', po_id, line_number, supplier_id, warehouse_id,
        dispatched_date, quantity
    from {{ ref('fct_receipt_line') }} where header_names_other_order
)

select
    e.exception,
    e.po_id,
    e.line_number,
    e.supplier_id,
    s.supplier_name,
    e.warehouse_id,
    w.warehouse_name,
    e.event_date,
    e.quantity
from found as e
inner join {{ ref('dim_supplier') }} as s on s.supplier_id = e.supplier_id
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = e.warehouse_id
