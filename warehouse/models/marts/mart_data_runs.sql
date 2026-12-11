{{ config(materialized='view') }} -- live: a failed run never reaches the next build
-- One row per attempt. A run with no end time is still running or was interrupted.
select
    run_id, delivery_id, started_at, finished_at,
    coalesce(outcome, 'unfinished') as outcome,
    failure_class,
    round(extract(epoch from finished_at - started_at)::numeric, 3) as duration_seconds
from {{ source('ops', 'run') }}
