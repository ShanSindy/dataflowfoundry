{{ config(materialized='view') }} -- live: a failed run never reaches the next build
-- Grain: one row per delivery that was loaded or refused. `first_seen_at` is the pipeline's first
-- attempt, not the time the source wrote the folder, which is not known. `published_at` is when the
-- delivery as now loaded first reached dashboards; reprocessing it moves that time.
with attempts as (
    select
        delivery_id,
        min(started_at) as first_seen_at,
        count(*) as attempts,
        max(run_id) as last_run_id
    from {{ source('ops', 'run') }}
    group by delivery_id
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
    d.source_rows,
    d.rejected_rows,
    d.failure_class,
    a.first_seen_at,
    a.attempts,
    a.last_run_id,
    d.updated_at as processed_at,
    p.publication_id,
    p.published_at
from {{ source('ops', 'delivery') }} as d
left join attempts as a on a.delivery_id = d.delivery_id
left join lateral (
    select publication_id, published_at
    from {{ source('ops', 'publication') }}
    where d.state = 'loaded' and last_load_seq >= d.load_seq
    order by publication_id
    limit 1
) as p on true
