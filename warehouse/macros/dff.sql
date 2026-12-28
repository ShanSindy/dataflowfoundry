{# Use the configured schema name as is: the schemas already exist and have owners. A build for
   publication puts the marts in a candidate schema instead (see transform.py). #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- set name = custom_schema_name | trim if custom_schema_name else target.schema -%}
    {{ env_var('DFF_MARTS_SCHEMA', 'marts') if name == 'marts' else name }}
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
   read. A record is selected if any of its versions belongs to a changed order.

   The ids of the key are passed as an array so that they are fetched by index, for the reason given
   at `newly_loaded`. Only a key is: on a column with no index, Postgres would compare every row with
   every element of the array, one by one. #}
{% macro current(entity) %}
{%- set keys = {'orders': ['order_id'], 'order_items': ['order_id', 'line_number'],
                'shipments': ['shipment_id'], 'shipment_items': ['shipment_id', 'line_number'],
                'returns': ['return_id']}[entity] -%}
{%- if is_incremental() -%}
{%- if keys[0] == 'order_id' -%}
    {%- set only = 's.order_id = any(array(select order_id from changed))' -%}
{%- else -%}
    {%- set only -%}
s.{{ keys[0] }} = any(array(select {{ keys[0] }} from {{ source('staging', entity) }}
    where order_id in (select order_id from changed)
    {%- if entity == 'shipment_items' %}
    union select shipment_id from {{ source('staging', 'shipments') }}
    where order_id in (select order_id from changed)
    {%- endif %}))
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

{# The array is read first, so the few new deliveries are fetched by index. Written as a join,
   Postgres cannot tell how few they are and reads the whole history. #}
{% macro newly_loaded(entity) %}
select s.* from {{ source('staging', entity) }} as s
where s.delivery_id = any(array(
    select d.delivery_id from {{ source('ops', 'delivery') }} as d
    where d.load_seq > {{ previous_water() }}
))
{% endmacro %}

{# Orders touched by anything delivered since this model was last built. A correction can move a
   record to another order, so this takes the order of every version of a changed record: the one
   that loses it has to be rewritten too. #}
{% macro changed_orders() %}
-- An order's and an order line's key contain the order, so every version of one names the same.
select n.order_id from ({{ newly_loaded('orders') }}) as n
union
select n.order_id from ({{ newly_loaded('order_items') }}) as n
{% set elsewhere = {'shipments': ['shipment_id'], 'shipment_items': ['shipment_id', 'line_number'],
                    'returns': ['return_id']} %}
{% for entity, key in elsewhere.items() %}
union
select v.order_id from {{ source('staging', entity) }} as v
where v.{{ key[0] }} = any(array(select n.{{ key[0] }} from ({{ newly_loaded(entity) }}) as n))
{%- if key | length > 1 %}
    and ({% for k in key %}v.{{ k }}{% if not loop.last %}, {% endif %}{% endfor %}) in (
        select {% for k in key %}n.{{ k }}{% if not loop.last %}, {% endif %}{% endfor %}
        from ({{ newly_loaded(entity) }}) as n)
{%- endif %}
{% endfor %}
union
-- A shipment is rewritten by its header's order, which need not be the order its items name.
select h.order_id from {{ source('staging', 'shipments') }} as h
where h.shipment_id = any(array(
    select n.shipment_id from ({{ newly_loaded('shipment_items') }}) as n))
{% endmacro %}

{# Orders whose stored region is no longer their warehouse's region. Comparing what was built with
   the dimension needs no watermark, and a re-sent but unchanged warehouse restates nothing. #}
{% macro moved_region_orders() %}
select t.order_id
from {{ this }} as t
inner join {{ ref('dim_warehouse') }} as w on w.warehouse_id = t.warehouse_id
where t.region_id is distinct from w.region_id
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

{# The date purchasing data runs to: the latest delivery that carried a purchasing file. A later
   retail-only delivery must not make open orders look overdue or the figures look current. #}
{% macro purchasing_as_of() -%}
select max(d.business_date) as day
from {{ source('ops', 'delivery') }} as d
where d.state = 'loaded' and exists (
    select from {{ source('ops', 'delivery_file') }} as f
    where f.delivery_id = d.delivery_id
        and f.entity in ('purchase_orders', 'purchase_order_lines',
                         'inbound_shipments', 'inbound_shipment_items')
)
{%- endmacro %}
