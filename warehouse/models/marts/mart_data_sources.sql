{{ config(materialized='view') }} -- live: a failed run never reaches the next build
-- Grain: one row per source file type ever loaded. A file is left out of a delivery when it has no
-- rows that day, so a source can be behind without being broken.
with loaded as (
    select delivery_id, business_date, updated_at
    from {{ source('ops', 'delivery') }}
    where state = 'loaded'
)

select
    f.entity,
    count(*) as files,
    max(d.business_date) as last_business_date,
    max(d.updated_at) as last_loaded_at,
    (select max(business_date) from loaded) - max(d.business_date) as days_behind
from {{ source('ops', 'delivery_file') }} as f
inner join loaded as d on d.delivery_id = f.delivery_id
group by f.entity
