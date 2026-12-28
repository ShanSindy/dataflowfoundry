# Warehouse model

Built by dbt from `staging` and published into `marts`. `warehouse` holds views giving the current
version of each source record, and the candidates of a build that is not yet published. The BI role
can read `marts` only.

```mermaid
erDiagram
  dim_product ||--o{ fct_order_line : product_key
  dim_customer ||--o{ fct_order_line : customer_id
  dim_warehouse ||--o{ fct_order_line : warehouse_id
  dim_warehouse ||--o{ fct_order_fulfillment : warehouse_id
  dim_warehouse ||--o{ fct_shipment : warehouse_id
  dim_product ||--o{ fct_return : product_key
  dim_product ||--o{ fct_inventory_snapshot : product_key
  dim_warehouse ||--o{ fct_inventory_movement : warehouse_id
```

## Facts

| Table | Grain (one row per) | Key | Build |
|---|---|---|---|
| fct_order_line | order line, current state | order_id, line_number | incremental |
| fct_order_fulfillment | order | order_id | incremental |
| fct_shipment | shipment, current state | shipment_id | incremental |
| fct_return | return | return_id | incremental |
| fct_inventory_movement | stock movement | movement_id | incremental |
| fct_inventory_snapshot | date, warehouse, product | the same three | incremental |

## Dimensions
- `dim_product` is type 2 (`product_key`, `valid_from`, `valid_to`, `is_current`) because margin and
  inventory value need the cost in force at the time. The first version covers all earlier time.
- `dim_warehouse` (with its region), `dim_customer` and `dim_date` hold current attributes. Regional
  analysis uses the order's warehouse, so customer history is not needed.
- There are no "unknown" members: ingestion quarantines rows whose references do not exist, and dbt
  relationship tests check it.

## Incremental behaviour
Each delivery gets `load_seq` in commit order. A model remembers the highest value it has seen and,
next time, rebuilds only the orders (or stock rows) touched by later deliveries, including orders
whose cost a late product correction changes. Marts and dimensions are rebuilt in full.

A correction can also move things, so two more sets of orders are rewritten:

- every order that any version of a changed record pointed to, so the order that loses a shipment or
  return is rebuilt along with the one that gains it;
- orders whose stored region differs from their warehouse's current region, so history follows a
  warehouse that moves. A test on every build checks this.

`dff transform --full-refresh` rebuilds everything. Use it after reprocessing a delivery in a way
that removes a row or a version: the incremental models do not delete a record that no longer exists
in staging, or notice that its current version changed back.

Moving a shipment to another order moves its items only if the corrected items keep the same
`(shipment_id, line_number)`. With a different line number they are new items and the old ones stay,
because there are no delete markers.

## Checks run on every build
Uniqueness and not-null keys, relationships, accepted statuses, no lost or duplicated order lines,
quantity and money identities, non-overlapping product versions, a snapshot for every day, each
snapshot equal to the sum of movements, mart totals equal to fact totals, and fact regions equal to
warehouse regions.

## Publication
`dff transform --data <root>` builds, checks and publishes in this order, under the load lock:

1. Copy the published incremental facts into `warehouse` and build every model there.
2. Run the data tests against those candidates.
3. Recompute totals from the validated files and compare them with the candidates.
4. Move the candidates into `marts` in one transaction.

A failure at any step leaves `marts` as it was, and the failed candidates stay in `warehouse` for
inspection until the next build, or until `init-warehouse` has something to create. See [decision 0004](decisions/0004-audited-publication.md). The
`mart_data_*` views read operational tables directly, so failed loads and builds still show.

Each publication is recorded in `ops.publication` in the transaction that makes it visible. Only this
release records them, so after an upgrade or a return from an earlier release the status is behind
what readers see until the next `transform`. `mart_data_history` gives each delivery's first
attempt, processing and publication times, `mart_data_status` the last publication and what is still
waiting, and `mart_data_sources` how far each source file is behind the newest delivery. The states
they report are defined in [data quality](data-quality.md#what-operators-are-told). Refused
deliveries have no row counts; their quarantined records are in the lake. The source's own write time
is not known. Deliveries published before this record existed show the first
publication made after the upgrade.

`dff reconcile` additionally recomputes totals from the validated Parquet files in Python and
compares them with the warehouse, including refunds and shipped units as attributed to order lines
and orders. It also checks that the files still hold the number of rows recorded as accepted.

Totals can agree while figures sit in the wrong place, so it also recomputes every fact row from the
files, every column except the build watermark, including the product version in force, and counts
the rows that differ, naming some of their keys. Three purchasing marts are compared the same way:
supplier performance (all but its region name), outstanding orders and exceptions. The dimensions
and other marts are not compared row by row. Most of the other marts have a total checked against the
facts; `mart_product_monthly`, `mart_fulfillment_daily` and descriptive names in the dimensions and
other marts are not checked by value.
A standalone `reconcile` takes the load lock, so it never compares a half-applied load or build.
