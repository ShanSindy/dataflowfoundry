select w.warehouse_id, w.warehouse_name, w.opened_on, r.region_id, r.region_name
from {{ ref('stg_warehouses') }} as w
inner join {{ ref('stg_regions') }} as r on r.region_id = w.region_id
