-- Grain: month of the original expected date, supplier and warehouse. Counts and sums only, so any
-- rate built from them can be re-aggregated. Definitions are in docs/metrics.md.
with as_of as (
    {{ purchasing_as_of() }}
),

judged as (
    select
        f.*,
        least(f.received_quantity, f.committed_quantity) as filled_quantity,
        -- A line that may only be missing its paperwork says nothing yet about the supplier.
        f.line_state = 'complete'
            or (f.line_state = 'closed_short' and f.unconfirmed_quantity = 0) as is_finished,
        a.day as data_through,
        -- Due once the original date has passed. A line with nothing wanted by then is not judged.
        f.original_expected_date < a.day and f.due_quantity > 0 as is_due,
        case
            when f.received_by_original_date >= f.due_quantity then 'on_time'
            when f.received_by_original_date + f.unconfirmed_by_original_date >= f.due_quantity
                then 'unconfirmed'
            else 'late'
        end as timing
    from {{ ref('fct_purchase_order_line') }} as f
    cross join as_of as a
)

select
    date_trunc('month', j.original_expected_date)::date as expected_month,
    j.supplier_id,
    s.supplier_name,
    j.warehouse_id,
    w.warehouse_name,
    w.region_name,
    count(*) as order_lines,
    sum(j.ordered_quantity) as ordered_quantity,
    sum(j.cancelled_quantity) as cancelled_quantity,
    sum(j.received_quantity) as received_quantity,
    sum(j.outstanding_quantity) as outstanding_quantity,
    sum(j.short_quantity) as short_quantity,
    sum(j.over_quantity) as over_quantity,
    count(*) filter (where j.is_due and j.timing = 'on_time') as lines_on_time,
    count(*) filter (where j.is_due and j.timing = 'late') as lines_late,
    count(*) filter (where j.is_due and j.timing = 'unconfirmed') as lines_unconfirmed,
    count(*) filter (where j.is_finished) as lines_finished,
    coalesce(sum(j.committed_quantity) filter (where j.is_finished), 0) as finished_committed,
    coalesce(sum(j.filled_quantity) filter (where j.is_finished), 0) as finished_filled,
    count(*) filter (where j.first_received_date is not null) as lines_received,
    count(*) filter (
        where j.first_received_date is not null
        and j.first_received_quantity < j.committed_quantity
    ) as lines_partial,
    coalesce(sum(j.first_received_date - j.ordered_date), 0) as first_lead_days,
    count(j.fulfilled_date) as lines_fulfilled,
    coalesce(sum(j.fulfilled_date - j.ordered_date), 0) as final_lead_days,
    count(*) filter (where j.expected_revisions > 0) as lines_revised,
    max(j.data_through) as data_through
from judged as j
inner join {{ ref('dim_supplier') }} as s on s.supplier_id = j.supplier_id
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = j.warehouse_id
group by 1, 2, 3, 4, 5, 6
