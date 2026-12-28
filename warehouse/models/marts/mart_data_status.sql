{{ config(materialized='view') }} -- live: a failed run never reaches the next build
-- Grain: one row. What dashboards show now, and what has not reached them.
with latest as (
    select * from {{ source('ops', 'publication') }} order by publication_id desc limit 1
)

select
    p.publication_id as last_publication_id,
    p.published_at as last_published_at,
    p.latest_business_date as published_business_date,
    p.reconciled as last_publication_reconciled,
    (
        select count(*) from {{ source('ops', 'delivery') }}
        where state = 'loaded' and load_seq > coalesce(p.last_load_seq, 0)
    ) as deliveries_awaiting_publication,
    (
        select count(*) from (
            select delivery_id from {{ source('ops', 'delivery') }} where state = 'failed'
            union
            -- Refused before it could be recorded as a delivery.
            select r.delivery_id from {{ source('ops', 'run') }} as r
            where r.outcome = 'failed' and not exists (
                select from {{ source('ops', 'delivery') }} as d
                where d.delivery_id = r.delivery_id
            )
        ) as refused
    ) as failed_deliveries,
    (
        select coalesce(sum(rejected_rows), 0) from {{ source('ops', 'delivery') }}
        where state = 'loaded'
    ) as quarantined_rows
from (select 1) as one_row
left join latest as p on true
