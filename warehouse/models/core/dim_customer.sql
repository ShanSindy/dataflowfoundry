-- Current attributes only: regional analysis uses the order's warehouse, so history is not needed.
select customer_id, customer_label, segment, region_id from {{ ref('stg_customers') }}
