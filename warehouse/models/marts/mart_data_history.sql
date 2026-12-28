{{ config(materialized='view') }} -- live: a failed run never reaches the next build
-- Grain: one row per delivery that was loaded or refused. `first_seen_at` is the pipeline's first
-- attempt, not the time the source wrote the folder, which is not known. `published_at` is when the
-- delivery as now loaded first reached dashboards; reprocessing it moves that time.
with attempts as (
    select
        delivery_id,
        min(started_at) as first_seen_at,
        count(*) as attempts,
        max(finished_at) as last_finished_at,
        max(run_id) as last_run_id,
        max(run_id) filter (where outcome = 'loaded') as loading_run_id,
        (array_agg(failure_class order by run_id desc))[1] as last_failure_class,
        bool_or(outcome = 'failed') as was_refused
    from {{ source('ops', 'run') }}
    group by delivery_id
),

deliveries as (
    select delivery_id, business_date, state, failure_class, source_rows, rejected_rows,
        updated_at, load_seq
    from {{ source('ops', 'delivery') }}
    union all
    -- Refused before it could be recorded as a delivery: a bad manifest, checksum or file.
    select a.delivery_id, null, 'failed', a.last_failure_class, null, null,
        a.last_finished_at, null
    from attempts as a
    where a.was_refused and not exists (
        select from {{ source('ops', 'delivery') }} as d where d.delivery_id = a.delivery_id
    )
)

select
    d.delivery_id,
    d.business_date,
    d.state,
    case
        when d.state = 'failed' then 'refused'
        when d.rejected_rows > 0 then 'records quarantined'
        else 'clean'
    end as quality_status,
    -- A refused delivery's row counts are not recorded, so they are empty rather than zero.
    case when d.state = 'loaded' then d.source_rows end as source_rows,
    case when d.state = 'loaded' then d.rejected_rows end as rejected_rows,
    d.failure_class,
    a.first_seen_at,
    a.attempts,
    case when d.state = 'loaded' then a.loading_run_id else a.last_run_id end as last_run_id,
    d.updated_at as processed_at,
    p.publication_id,
    p.published_at,
    p.reconciled as publication_reconciled
from deliveries as d
left join attempts as a on a.delivery_id = d.delivery_id
left join lateral (
    select publication_id, published_at, reconciled
    from {{ source('ops', 'publication') }}
    where d.state = 'loaded' and last_load_seq >= d.load_seq
    order by publication_id
    limit 1
) as p on true
