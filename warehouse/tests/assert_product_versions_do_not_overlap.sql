select product_id from {{ ref('dim_product') }}
group by product_id
having count(*) filter (where is_current) <> 1
union all
select a.product_id
from {{ ref('dim_product') }} as a
inner join {{ ref('dim_product') }} as b
    on a.product_id = b.product_id and a.product_key <> b.product_key
    and a.valid_from < b.valid_to and b.valid_from < a.valid_to
