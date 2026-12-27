# Source data dictionary

Generated from `src/dataflowfoundry/contracts.py` (contract version 2) with
`python -m dataflowfoundry data-dictionary`. Do not edit by hand.

Each delivery folder is named for a business date and holds the files below plus `manifest.json`
(row count, size and SHA-256 per file). A file is absent when it has no rows that day. Rows are
versions: a changed record is delivered again with a later `updated_at`.

The manifest names the contract version it follows. Versions accepted:
1, 2. A file marked "from version 2" may not appear in an older
delivery.

## regions.csv

Business key: region_id

| Column | Type | Rules |
|---|---|---|
| region_id | id |  |
| region_name | text |  |
| updated_at | timestamp | When the source last changed the row |

## warehouses.csv

Business key: warehouse_id

| Column | Type | Rules |
|---|---|---|
| warehouse_id | id |  |
| warehouse_name | text |  |
| region_id | id | references regions |
| opened_on | date |  |
| updated_at | timestamp | When the source last changed the row |

## suppliers.csv

Business key: supplier_id

| Column | Type | Rules |
|---|---|---|
| supplier_id | id |  |
| supplier_name | text |  |
| updated_at | timestamp | When the source last changed the row |

## categories.csv

Business key: category_id

| Column | Type | Rules |
|---|---|---|
| category_id | id |  |
| category_name | text |  |
| updated_at | timestamp | When the source last changed the row |

## products.csv

Business key: product_id

| Column | Type | Rules |
|---|---|---|
| product_id | id |  |
| sku | text |  |
| product_name | text |  |
| category_id | id | references categories |
| supplier_id | id | references suppliers |
| list_price | money | minimum 1 cents |
| unit_cost | money | minimum 1 cents |
| currency | currency | ISO 4217; only USD in this release |
| updated_at | timestamp | When the source last changed the row |

## customers.csv

Business key: customer_id

| Column | Type | Rules |
|---|---|---|
| customer_id | id |  |
| customer_label | text | Invented label, not a person's name |
| region_id | id | references regions |
| segment | enum | one of consumer, small_business, corporate |
| updated_at | timestamp | When the source last changed the row |

## orders.csv

Business key: order_id

| Column | Type | Rules |
|---|---|---|
| order_id | id |  |
| customer_id | id | references customers |
| warehouse_id | id | references warehouses |
| ordered_at | timestamp |  |
| promised_ship_date | date |  |
| status | enum | one of placed, partially_shipped, shipped, cancelled |
| currency | currency | ISO 4217; only USD in this release |
| updated_at | timestamp | When the source last changed the row |

## order_items.csv

Business key: order_id, line_number

| Column | Type | Rules |
|---|---|---|
| order_id | id | references orders |
| line_number | int | minimum 1 |
| product_id | id | references products |
| quantity | int | minimum 1 |
| unit_price | money | minimum 0 cents |
| discount_amount | money | minimum 0 cents; Discount on the whole line |
| updated_at | timestamp | When the source last changed the row |

## shipments.csv

Business key: shipment_id

| Column | Type | Rules |
|---|---|---|
| shipment_id | id |  |
| order_id | id | references orders |
| warehouse_id | id | references warehouses |
| carrier | enum | one of northline, bluefreight, parcelworks |
| shipped_at | timestamp |  |
| promised_delivery_date | date |  |
| delivered_at | timestamp | may be empty |
| updated_at | timestamp | When the source last changed the row |

## shipment_items.csv

Business key: shipment_id, line_number

| Column | Type | Rules |
|---|---|---|
| shipment_id | id | references shipments |
| order_id | id | references orders |
| line_number | int | minimum 1 |
| quantity | int | minimum 1 |
| updated_at | timestamp | When the source last changed the row |

## returns.jsonl

Business key: return_id

| Column | Type | Rules |
|---|---|---|
| return_id | id |  |
| order_id | id | references orders |
| line_number | int | minimum 1 |
| quantity | int | minimum 1 |
| refund_amount | money | minimum 0 cents |
| reason | enum | one of damaged, wrong_item, not_as_described, no_longer_wanted |
| returned_at | timestamp |  |
| updated_at | timestamp | When the source last changed the row |

## inventory_movements.jsonl

Business key: movement_id

| Column | Type | Rules |
|---|---|---|
| movement_id | id |  |
| warehouse_id | id | references warehouses |
| product_id | id | references products |
| movement_type | enum | one of receipt, shipment, return, adjustment |
| quantity | int | Signed: positive adds stock |
| occurred_at | timestamp |  |
| updated_at | timestamp | When the source last changed the row |

## inventory_snapshots.csv

Business key: snapshot_date, warehouse_id, product_id

| Column | Type | Rules |
|---|---|---|
| snapshot_date | date | Stock at the end of this UTC date |
| warehouse_id | id | references warehouses |
| product_id | id | references products |
| on_hand | int | minimum 0 |
| updated_at | timestamp | When the source last changed the row |

## purchase_orders.csv

Business key: po_id, from version 2

| Column | Type | Rules |
|---|---|---|
| po_id | id |  |
| supplier_id | id | references suppliers |
| warehouse_id | id | references warehouses; Where the goods are to be sent |
| ordered_at | timestamp |  |
| status | enum | one of open, closed, cancelled; closed: nothing more is expected, whatever has arrived |
| updated_at | timestamp | When the source last changed the row |

## purchase_order_lines.csv

Business key: po_id, line_number, from version 2

| Column | Type | Rules |
|---|---|---|
| po_id | id | references purchase_orders |
| line_number | int | minimum 1 |
| product_id | id | references products |
| ordered_quantity | int | minimum 1 |
| cancelled_quantity | int | minimum 0; Part no longer wanted |
| expected_date | date | Current promise. The earliest version delivered holds the original |
| updated_at | timestamp | When the source last changed the row |

## inbound_shipments.csv

Business key: inbound_id, from version 2

| Column | Type | Rules |
|---|---|---|
| inbound_id | id |  |
| po_id | id | references purchase_orders |
| warehouse_id | id | references warehouses; Where it was sent |
| dispatched_at | timestamp |  |
| received_at | timestamp | may be empty; Empty until the warehouse confirms receipt |
| updated_at | timestamp | When the source last changed the row |

## inbound_shipment_items.csv

Business key: inbound_id, line_number, from version 2

| Column | Type | Rules |
|---|---|---|
| inbound_id | id | references inbound_shipments |
| po_id | id | references purchase_orders |
| line_number | int | minimum 1; Line of the purchase order |
| quantity | int | minimum 1; May exceed what was ordered |
| updated_at | timestamp | When the source last changed the row |
