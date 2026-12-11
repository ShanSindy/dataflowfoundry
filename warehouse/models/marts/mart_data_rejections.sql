select delivery_id, entity, rule, count(*) as rejected_rows
from {{ source('ops', 'rejection') }}
group by 1, 2, 3
