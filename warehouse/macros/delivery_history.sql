{#
  One row per delivery name the pipeline has tried. A macro because two views need it and a
  publication replaces views one at a time, so neither may depend on the other.

  load_result (history): loaded | loaded, records quarantined | refused | never found | unfinished
  source_status (the inbox, when last checked): intact | missing | invalid | changed | not checked
  current_status: what to tell an operator now. `clean` needs a load without quarantined rows and
  a source seen intact.
#}
{% macro delivery_history() %}
with attempts as (
    select
        delivery_id,
        min(started_at) as first_seen_at,
        count(*) as attempts,
        count(*) filter (
            where outcome = 'failed' and failure_class is distinct from 'not_found'
        ) as refusals,
        max(finished_at) as last_finished_at,
        min(finished_at) filter (where outcome = 'loaded') as first_loaded_at,
        max(run_id) as last_run_id,
        max(run_id) filter (where outcome = 'loaded') as loading_run_id,
        (array_agg(failure_class order by run_id desc) filter (where outcome = 'failed'))[1]
            as last_failure_class,
        bool_or(outcome = 'failed') as ever_failed,
        bool_or(outcome is null) as ever_unfinished,
        min(started_at) as last_started_at
    from {{ source('ops', 'run') }}
    group by delivery_id
),

inbox as (
    select distinct on (delivery_id) delivery_id, state, first_seen_at as since, last_checked_at
    from {{ source('ops', 'source_state') }}
    order by delivery_id, observation_id desc
),

recorded as (
    select delivery_id, business_date, state, failure_class, source_rows, rejected_rows,
        late_rows, updated_at, load_seq
    from {{ source('ops', 'delivery') }}
    union all
    -- Tried but never recorded as a delivery: refused early, never found or cut off.
    select a.delivery_id, null, 'failed', a.last_failure_class, null, null, null,
        coalesce(a.last_finished_at, a.last_started_at), null
    from attempts as a
    where (a.ever_failed or a.ever_unfinished) and not exists (
        select from {{ source('ops', 'delivery') }} as d where d.delivery_id = a.delivery_id
    )
),

described as (
    select
        d.*,
        a.first_seen_at,
        a.attempts,
        coalesce(a.refusals, 0) as refusals,
        case when d.state = 'loaded' then a.loading_run_id else a.last_run_id end as last_run_id,
        coalesce(i.state, 'not checked') as source_status,
        i.since as source_status_since,
        i.last_checked_at as source_checked_at,
        case
            when d.state = 'loaded' and d.rejected_rows > 0 then 'loaded, records quarantined'
            when d.state = 'loaded' then 'loaded'
            when d.load_seq is not null or a.refusals > 0 then 'refused'
            when a.ever_failed then 'never found'
            else 'unfinished'
        end as load_result,
        -- A refused delivery is taken as corrected once a later `<name>-suffix` delivery loads.
        case when d.state = 'failed' then (
            select min(c.delivery_id) from {{ source('ops', 'delivery') }} as c
            where c.state = 'loaded' and starts_with(c.delivery_id, d.delivery_id || '-')
                and c.updated_at > d.updated_at
        ) end as correction_delivery_id,
        d.state = 'loaded' and exists (
            select from {{ source('ops', 'delivery') }} as o
            inner join attempts as oa on oa.delivery_id = o.delivery_id
            where o.state = 'loaded' and o.business_date > d.business_date
                and oa.first_loaded_at < a.first_seen_at
        ) as arrived_late
    from recorded as d
    left join attempts as a on a.delivery_id = d.delivery_id
    left join inbox as i on i.delivery_id = d.delivery_id
)

select
    h.delivery_id,
    h.business_date,
    case
        when h.load_result = 'never found' then 'name not found'
        when h.load_result = 'unfinished' then 'unfinished attempt'
        when h.load_result = 'refused' and h.correction_delivery_id is not null
            then 'refused, correction loaded'
        when h.load_result = 'refused' and h.source_status = 'missing' then 'refused, folder removed'
        when h.load_result = 'refused' then 'refused'
        when h.source_status in ('missing', 'invalid', 'changed') then 'source ' || h.source_status
        when h.source_status = 'not checked' then 'source not checked'
        when h.rejected_rows > 0 then 'records quarantined'
        else 'clean'
    end as current_status,
    h.load_result,
    h.source_status,
    h.source_status_since,
    h.source_checked_at,
    -- A refused delivery's row counts are not recorded, so they are empty rather than zero.
    case when h.state = 'loaded' then h.source_rows end as source_rows,
    case when h.state = 'loaded' then h.rejected_rows end as rejected_rows,
    case when h.state = 'loaded' then h.late_rows end as late_rows,
    h.failure_class,
    h.correction_delivery_id,
    h.arrived_late,
    h.first_seen_at,
    h.attempts,
    h.refusals,
    h.last_run_id,
    h.updated_at as processed_at,
    p.publication_id,
    p.published_at,
    p.reconciled as publication_reconciled
from described as h
left join lateral (
    select publication_id, published_at, reconciled
    from {{ source('ops', 'publication') }}
    where h.state = 'loaded' and last_load_seq >= h.load_seq
    order by publication_id
    limit 1
) as p on true
{% endmacro %}
