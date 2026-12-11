-- Joins must neither multiply nor lose order lines.
select 'duplicate' as problem, order_id, line_number
from {{ ref('fct_order_line') }}
group by order_id, line_number
having count(*) > 1
union all
select 'missing', s.order_id, s.line_number
from {{ ref('stg_order_items') }} as s
left join {{ ref('fct_order_line') }} as f
    on f.order_id = s.order_id and f.line_number = s.line_number
where f.order_id is null
