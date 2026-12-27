-- Grain: one row per purchase order line, current state. A commitment, not stock: quantities that
-- arrived come only from inbound shipments with a confirmed receipt.
-- Rebuilt in full each time, so a correction leaves nothing behind.
-- Nested loops are ruled out: soon after a first load the planner can take these tables for tiny,
-- and one such plan ran for 93 s instead of a few.
{{ config(pre_hook='set local enable_nestloop = off') }}
with versions as (
    select
        po_id,
        line_number,
        cancelled_quantity,
        expected_date,
        (updated_at at time zone 'UTC')::date as changed_on,
        updated_at,
        lag(expected_date) over line as previous_expected_date,
        first_value(expected_date) over line as original_expected_date
    from {{ source('staging', 'purchase_order_lines') }}
    window line as (partition by po_id, line_number order by updated_at)
),

promises as (
    select
        po_id,
        line_number,
        original_expected_date,
        count(*) filter (where expected_date <> previous_expected_date) as expected_revisions,
        -- What had been cancelled by the original date. Cancelling later does not undo lateness.
        coalesce(
            (array_agg(cancelled_quantity order by updated_at desc)
                filter (where changed_on <= original_expected_date))[1],
            0
        ) as cancelled_by_original_date
    from versions
    group by po_id, line_number, original_expected_date
),

items as (
    select
        i.po_id,
        i.line_number,
        i.quantity,
        (h.dispatched_at at time zone 'UTC')::date as dispatched_date,
        (h.received_at at time zone 'UTC')::date as received_date
    from {{ ref('stg_inbound_shipment_items') }} as i
    inner join {{ ref('stg_inbound_shipments') }} as h on h.inbound_id = i.inbound_id
),

arrivals as (
    select
        po_id,
        line_number,
        received_date,
        sum(quantity) as quantity,
        sum(sum(quantity)) over (partition by po_id, line_number order by received_date)
            as running
    from items
    where received_date is not null
    group by po_id, line_number, received_date
),

lines as (
    select
        l.po_id,
        l.line_number,
        o.supplier_id,
        o.warehouse_id,
        o.status as po_status,
        o.ordered_at,
        l.product_id,
        l.ordered_quantity,
        l.cancelled_quantity,
        greatest(l.ordered_quantity - l.cancelled_quantity, 0) as committed_quantity,
        p.original_expected_date,
        l.expected_date as current_expected_date,
        p.expected_revisions,
        greatest(l.ordered_quantity - p.cancelled_by_original_date, 0) as due_quantity
    from {{ ref('stg_purchase_order_lines') }} as l
    inner join {{ ref('stg_purchase_orders') }} as o on o.po_id = l.po_id
    inner join promises as p on p.po_id = l.po_id and p.line_number = l.line_number
),

received as (
    select
        l.po_id,
        l.line_number,
        sum(a.quantity) as quantity,
        sum(a.quantity) filter (where a.received_date <= l.original_expected_date)
            as by_original_date,
        min(a.received_date) as first_date,
        (array_agg(a.quantity order by a.received_date))[1] as first_quantity,
        max(a.received_date) as last_date,
        min(a.received_date) filter (
            where a.running >= l.committed_quantity and l.committed_quantity > 0
        ) as fulfilled_date
    from lines as l
    inner join arrivals as a on a.po_id = l.po_id and a.line_number = l.line_number
    group by l.po_id, l.line_number
),

unconfirmed as (
    select
        l.po_id,
        l.line_number,
        sum(i.quantity) as quantity,
        sum(i.quantity) filter (where i.dispatched_date <= l.original_expected_date)
            as by_original_date
    from lines as l
    inner join items as i on i.po_id = l.po_id and i.line_number = l.line_number
    where i.received_date is null
    group by l.po_id, l.line_number
),

counted as (
    select
        l.*,
        coalesce(r.quantity, 0) as received_quantity,
        coalesce(r.by_original_date, 0) as received_by_original_date,
        coalesce(u.quantity, 0) as unconfirmed_quantity,
        coalesce(u.by_original_date, 0) as unconfirmed_by_original_date,
        r.first_date as first_received_date,
        coalesce(r.first_quantity, 0) as first_received_quantity,
        r.last_date as last_received_date,
        r.fulfilled_date
    from lines as l
    left join received as r on r.po_id = l.po_id and r.line_number = l.line_number
    left join unconfirmed as u on u.po_id = l.po_id and u.line_number = l.line_number
)

select
    c.po_id,
    c.line_number,
    c.supplier_id,
    c.warehouse_id,
    w.region_id,
    c.product_id,
    d.product_key,
    (c.ordered_at at time zone 'UTC')::date as ordered_date,
    c.po_status,
    c.original_expected_date,
    c.current_expected_date,
    c.expected_revisions,
    c.ordered_quantity,
    c.cancelled_quantity,
    c.committed_quantity,
    c.due_quantity,
    c.received_quantity,
    c.received_by_original_date,
    c.unconfirmed_quantity,
    c.unconfirmed_by_original_date,
    case when c.po_status = 'open'
        then greatest(c.committed_quantity - c.received_quantity, 0) else 0
    end as outstanding_quantity,
    case when c.po_status = 'closed'
        then greatest(c.committed_quantity - c.received_quantity, 0) else 0
    end as short_quantity,
    greatest(c.received_quantity - c.committed_quantity, 0) as over_quantity,
    c.first_received_date,
    c.first_received_quantity,
    c.last_received_date,
    c.fulfilled_date,
    case
        when c.po_status = 'cancelled' or c.committed_quantity = 0 then 'cancelled'
        when c.received_quantity >= c.committed_quantity then 'complete'
        when c.po_status = 'open' then 'open'
        else 'closed_short'
    end as line_state
from counted as c
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = c.warehouse_id
inner join {{ ref('dim_product') }} as d
    on d.product_id = c.product_id
    and c.ordered_at >= d.valid_from and c.ordered_at < d.valid_to
