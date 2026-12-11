select
    delivery_id, business_date, state, failure_class,
    source_rows, accepted_rows, rejected_rows, late_rows, updated_at as processed_at
from {{ source('ops', 'delivery') }}
