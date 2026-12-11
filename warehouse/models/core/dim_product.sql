-- Type 2: cost and category must be those in force when an order was placed.
with versions as (
    select
        p.*,
        row_number() over (partition by p.product_id order by p.updated_at) as version_number,
        lead(p.updated_at) over (partition by p.product_id order by p.updated_at) as next_change
    from {{ source('staging', 'products') }} as p
)

select
    md5(v.product_id || '|' || extract(epoch from v.updated_at)::bigint) as product_key,
    v.product_id,
    v.sku,
    v.product_name,
    v.category_id,
    c.category_name,
    v.supplier_id,
    s.supplier_name,
    v.list_price_cents,
    v.unit_cost_cents,
    case when v.version_number = 1 then timestamptz '1900-01-01 00:00+00' else v.updated_at end
        as valid_from,
    coalesce(v.next_change, timestamptz '9999-12-31 00:00+00') as valid_to,
    v.next_change is null as is_current
from versions as v
inner join {{ ref('stg_categories') }} as c on c.category_id = v.category_id
inner join {{ ref('stg_suppliers') }} as s on s.supplier_id = v.supplier_id
