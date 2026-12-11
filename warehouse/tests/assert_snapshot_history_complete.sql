-- Stockout and turnover figures are only meaningful with a snapshot for every day.
select warehouse_id, product_id
from {{ ref('fct_inventory_snapshot') }}
group by warehouse_id, product_id
having count(*) <> max(snapshot_date) - min(snapshot_date) + 1
    or max(snapshot_date) <> (select max(snapshot_date) from {{ ref('fct_inventory_snapshot') }})
