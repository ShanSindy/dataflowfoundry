{# Use the configured schema name as is: the schemas already exist and have owners. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ custom_schema_name | trim if custom_schema_name else target.schema }}
{%- endmacro %}

{# Current version of each business key. #}
{% macro latest(entity, keys, only=none) %}
select distinct on ({% for k in keys %}s.{{ k }}{% if not loop.last %}, {% endif %}{% endfor %})
    s.*, d.load_seq
from {{ source('staging', entity) }} as s
inner join {{ source('ops', 'delivery') }} as d on d.delivery_id = s.delivery_id
{% if only %}where {{ only }}{% endif %}
order by {% for k in keys %}s.{{ k }}, {% endfor %}s.updated_at desc
{% endmacro %}

{# The staging view, except in an incremental build: there, resolve current versions only for the
   records of the orders being rewritten. The view would sort all of history first and filter
   after, because Postgres does not push a join through DISTINCT ON.

   The filter always names a column of the record's key, so every version of a selected record is
   read. A record is selected if any of its versions belongs to a changed order. #}
{% macro current(entity) %}
{%- set keys = {'orders': ['order_id'], 'order_items': ['order_id', 'line_number'],
                'shipments': ['shipment_id'], 'shipment_items': ['shipment_id', 'line_number'],
                'returns': ['return_id']}[entity] -%}
{%- if is_incremental() -%}
{%- if keys[0] == 'order_id' -%}
    {%- set only = 's.order_id in (select order_id from changed)' -%}
{%- else -%}
    {%- set only -%}
s.{{ keys[0] }} in (select {{ keys[0] }} from {{ source('staging', entity) }}
    where order_id in (select order_id from changed)
    {%- if entity == 'shipment_items' %}
    union select shipment_id from {{ source('staging', 'shipments') }}
    where order_id in (select order_id from changed)
    {%- endif %})
    {%- endset -%}
{%- endif -%}
({{ latest(entity, keys, only) }})
{%- else -%}
{{ ref('stg_' ~ entity) }}
{%- endif -%}
{% endmacro %}

{# Highest delivery sequence when this model is built. #}
{% macro high_water() -%}
(select coalesce(max(load_seq), 0) from {{ source('ops', 'delivery') }} where state = 'loaded')
{%- endmacro %}

{% macro previous_water() -%}
(select coalesce(max(load_seq), 0) from {{ this }})
{%- endmacro %}

{% macro newly_loaded(entity) %}
select s.* from {{ source('staging', entity) }} as s
inner join {{ source('ops', 'delivery') }} as d on d.delivery_id = s.delivery_id
where d.load_seq > {{ previous_water() }}
{% endmacro %}

{# Orders touched by anything delivered since this model was last built. #}
{% macro changed_orders() %}
{% for entity in ['orders', 'order_items', 'shipments', 'shipment_items', 'returns'] %}
select n.order_id from ({{ newly_loaded(entity) }}) as n
{% if not loop.last %}union{% endif %}
{% endfor %}
{% endmacro %}

{# Orders whose product cost may have been restated by a newly delivered product version. #}
{% macro restated_orders() %}
select i.order_id
from ({{ newly_loaded('products') }}) as p
inner join {{ ref('stg_order_items') }} as i on i.product_id = p.product_id
inner join {{ ref('stg_orders') }} as o on o.order_id = i.order_id
where o.ordered_at >= p.updated_at
   or p.updated_at = (select min(v.updated_at) from {{ source('staging', 'products') }} as v
                      where v.product_id = p.product_id)
{% endmacro %}
