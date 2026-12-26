-- A warehouse that moves region must take its history with it, incrementally or not.
{% for fact in ['fct_order_line', 'fct_order_fulfillment', 'fct_shipment', 'fct_return'] %}
select '{{ fact }}' as fact, f.warehouse_id
from {{ ref(fact) }} as f
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = f.warehouse_id
where f.region_id is distinct from w.region_id
{% if not loop.last %}union all{% endif %}
{% endfor %}
