{{ config(materialized='view') }} -- live: a failed run never reaches the next build
-- Grain: one row. What dashboards show now, how far it has been checked, and what has not reached
-- them. A publication's state is the newest verdict on it: `validated`, `unchecked` or
-- `failed validation`. A later standalone check replaces the verdict made at publication.
with publications as (
    select
        p.publication_id,
        p.published_at,
        p.last_load_seq,
        p.latest_business_date,
        coalesce(
            (
                select case s.result when 'passed' then 'validated' else 'failed validation' end
                from {{ source('ops', 'step') }} as s
                where s.step = 'reconcile' and s.publication_id = p.publication_id
                    and s.result in ('passed', 'failed')
                order by s.step_id desc
                limit 1
            ),
            case when p.reconciled then 'validated' else 'unchecked' end
        ) as verdict
    from {{ source('ops', 'publication') }} as p
),

latest as (
    select * from publications order by publication_id desc limit 1
),

validated as (
    select publication_id, published_at from publications
    where verdict = 'validated' order by publication_id desc limit 1
),

build as (
    select step_id, result, outcome, finished_at from {{ source('ops', 'step') }}
    where step = 'transform' order by step_id desc limit 1
),

history as (
    select current_status
    from ({{ delivery_history() }}) as h
)

select
    p.publication_id as last_publication_id,
    p.published_at as last_published_at,
    p.latest_business_date as published_business_date,
    current_date - p.latest_business_date as days_since_published_business_date,
    coalesce(p.verdict, 'nothing published') as last_publication_state,
    v.publication_id as last_validated_publication_id,
    v.published_at as last_validated_published_at,
    b.step_id as last_build_id,
    coalesce(b.result, b.outcome) as last_build_result,
    b.finished_at as last_build_at,
    (
        select count(*) from {{ source('ops', 'delivery') }}
        where state = 'loaded' and load_seq > coalesce(p.last_load_seq, 0)
    ) as deliveries_awaiting_publication,
    -- Removing a refused folder resolves nothing, so it still counts.
    (
        select count(*) from history
        where current_status in ('refused', 'refused, folder removed')
    ) as unresolved_refusals,
    (
        select count(*) from history
        where current_status in ('source missing', 'source invalid', 'source changed')
    ) as source_problems,
    (
        select coalesce(sum(rejected_rows), 0) from {{ source('ops', 'delivery') }}
        where state = 'loaded'
    ) as quarantined_rows
from (select 1) as one_row
left join latest as p on true
left join validated as v on true
left join build as b on true
