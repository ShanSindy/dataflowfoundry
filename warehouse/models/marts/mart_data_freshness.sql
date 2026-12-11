select
    max(business_date) as latest_business_date,
    max(updated_at) as latest_load_at,
    now() as built_at
from {{ source('ops', 'delivery') }}
where state = 'loaded'
