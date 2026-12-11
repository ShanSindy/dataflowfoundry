{{ config(materialized='view') }} -- live: a failed run never reaches the next build
select
    step_id, step, started_at, finished_at, outcome, detail,
    round(extract(epoch from finished_at - started_at)::numeric, 3) as duration_seconds
from {{ source('ops', 'step') }}
