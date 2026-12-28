-- Each snapshot is the sum of all movements up to the end of its date.
-- The ids are sorted byte by byte: equality is the same as under the database's collation, only the
-- order of the groups differs, and nothing here depends on that. Sorting a million rows is faster.
with moved as (
    select warehouse_id collate "C" as warehouse_id, product_id collate "C" as product_id,
        occurred_date as day, sum(quantity) as quantity
    from {{ ref('fct_inventory_movement') }}
    group by 1, 2, 3
),

running as (
    select
        s.snapshot_date, s.warehouse_id, s.product_id, s.on_hand,
        sum(coalesce(m.quantity, 0)) over (
            partition by s.warehouse_id collate "C", s.product_id collate "C"
            order by s.snapshot_date
        ) as expected
    from {{ ref('fct_inventory_snapshot') }} as s
    left join moved as m
        on m.warehouse_id = s.warehouse_id collate "C" and m.product_id = s.product_id collate "C"
        and m.day = s.snapshot_date
)

select * from running where on_hand <> expected
