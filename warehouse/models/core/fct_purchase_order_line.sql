-- Grain: one row per purchase order line, current state. A commitment, not stock: quantities that
-- arrived come only from inbound shipments with a confirmed receipt.
-- Rebuilt in full each time, so a correction leaves nothing behind.
-- Nested loops are ruled out: after the window and DISTINCT ON steps the planner expects a few dozen
-- rows where there are thousands, and one such plan ran for 93 s instead of a few.
{{ config(pre_hook='set local enable_nestloop = off') }}
with versions as (
    select
        v.po_id,
        v.line_number,
        v.ordered_quantity,
        v.cancelled_quantity,
        v.expected_date,
        v.updated_at,
        (v.updated_at at time zone 'UTC')::date as changed_on,
        lag(v.expected_date) over stamped as previous_expected_date,
        first_value(v.expected_date) over stamped as earliest_stamped_date,
        first_value(v.expected_date) over (
            partition by v.po_id, v.line_number
            order by d.business_date, d.delivery_id, v.updated_at
        ) as first_delivered_date
    from {{ source('staging', 'purchase_order_lines') }} as v
    inner join {{ source('ops', 'delivery') }} as d on d.delivery_id = v.delivery_id
    window stamped as (partition by v.po_id, v.line_number order by v.updated_at)
),

-- The first promise is the earlier of the first one delivered and the earliest one stamped: a
-- version backdated later cannot move it out, nor can an original that simply arrived late.
promises as (
    select
        po_id,
        line_number,
        least(earliest_stamped_date, first_delivered_date) as original_expected_date,
        count(*) filter (where expected_date <> previous_expected_date) as expected_revisions
    from versions
    group by po_id, line_number, earliest_stamped_date, first_delivered_date
),

-- What was wanted on that date: the line as it then stood, or its first version if it was not yet
-- there. Changing either quantity afterwards does not change whether it was late.
owed as (
    select distinct on (v.po_id, v.line_number)
        v.po_id,
        v.line_number,
        greatest(v.ordered_quantity - v.cancelled_quantity, 0) as quantity
    from versions as v
    inner join promises as p on p.po_id = v.po_id and p.line_number = v.line_number
    order by
        v.po_id,
        v.line_number,
        (v.changed_on <= p.original_expected_date) desc,
        case when v.changed_on <= p.original_expected_date then v.updated_at end desc,
        v.updated_at
),

-- Whether the order stood cancelled on that date: the header as it then was, or its first version.
-- An order reopened before the date is owed again; one cancelled after it stays judged.
header_then as (
    select distinct on (p.po_id, p.line_number)
        p.po_id,
        p.line_number,
        h.status = 'cancelled' as was_cancelled
    from promises as p
    inner join {{ source('staging', 'purchase_orders') }} as h on h.po_id = p.po_id
    order by
        p.po_id,
        p.line_number,
        ((h.updated_at at time zone 'UTC')::date <= p.original_expected_date) desc,
        case when (h.updated_at at time zone 'UTC')::date <= p.original_expected_date
            then h.updated_at end desc,
        h.updated_at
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
        case when t.was_cancelled then 0 else d.quantity end as due_quantity
    from {{ ref('stg_purchase_order_lines') }} as l
    inner join {{ ref('stg_purchase_orders') }} as o on o.po_id = l.po_id
    inner join promises as p on p.po_id = l.po_id and p.line_number = l.line_number
    inner join owed as d on d.po_id = l.po_id and d.line_number = l.line_number
    inner join header_then as t on t.po_id = l.po_id and t.line_number = l.line_number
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
    -- Goods sent but never confirmed are not known to be short.
    case when c.po_status = 'closed'
        then greatest(c.committed_quantity - c.received_quantity - c.unconfirmed_quantity, 0) else 0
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
        when c.received_quantity + c.unconfirmed_quantity >= c.committed_quantity
            then 'closed_unconfirmed'
        else 'closed_short'
    end as line_state
from counted as c
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = c.warehouse_id
inner join {{ ref('dim_product') }} as d
    on d.product_id = c.product_id
    and c.ordered_at >= d.valid_from and c.ordered_at < d.valid_to
