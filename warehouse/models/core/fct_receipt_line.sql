-- Grain: one row per inbound shipment item, current state. `received_date` is empty until the
-- warehouse confirms receipt; until then nothing here counts as stock that arrived.
-- Nested loops are ruled out: soon after a first load the planner can take these tables for tiny,
-- and one such plan ran for 93 s instead of a few.
{{ config(pre_hook='set local enable_nestloop = off') }}
select
    i.inbound_id,
    i.line_number,
    i.po_id,
    l.supplier_id,
    h.warehouse_id,
    l.warehouse_id as ordered_warehouse_id,
    w.region_id,
    l.product_id,
    l.ordered_date,
    l.original_expected_date,
    (h.dispatched_at at time zone 'UTC')::date as dispatched_date,
    (h.received_at at time zone 'UTC')::date as received_date,
    i.quantity,
    h.po_id <> i.po_id as header_names_other_order
from {{ ref('stg_inbound_shipment_items') }} as i
inner join {{ ref('stg_inbound_shipments') }} as h on h.inbound_id = i.inbound_id
inner join {{ ref('fct_purchase_order_line') }} as l
    on l.po_id = i.po_id and l.line_number = i.line_number
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = h.warehouse_id
