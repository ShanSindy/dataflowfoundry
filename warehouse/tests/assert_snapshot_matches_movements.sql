-- Each snapshot is the sum of all movements up to the end of its date.
with moved as (
    select warehouse_id, product_id, occurred_date as day, sum(quantity) as quantity
    from {{ ref('fct_inventory_movement') }}
    group by 1, 2, 3
),

running as (
    select
        s.snapshot_date, s.warehouse_id, s.product_id, s.on_hand,
        sum(coalesce(m.quantity, 0)) over (
            partition by s.warehouse_id, s.product_id order by s.snapshot_date
        ) as expected
    from {{ ref('fct_inventory_snapshot') }} as s
    left join moved as m
        on m.warehouse_id = s.warehouse_id and m.product_id = s.product_id
        and m.day = s.snapshot_date
)

select * from running where on_hand <> expected
