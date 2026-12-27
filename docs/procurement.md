# Procurement

What was ordered from each supplier, against what physically arrived. From contract version 2; a
version 1 delivery has no procurement files and loads as before, leaving these models empty.
Column types and rules for the four source files are in the [data dictionary](data-dictionary.md).

## Commitment and receipt

A purchase order line is a commitment. Nothing counts as received until an inbound shipment for it
has a `received_at`. Receiving does not by itself say anything about payment, invoices or accounting
value, and none of those are modelled.

| Source | Key | Says |
|---|---|---|
| `purchase_orders` | `po_id` | supplier, destination warehouse, order time, status `open`, `closed` or `cancelled` |
| `purchase_order_lines` | `po_id`, `line_number` | product, ordered and cancelled quantity, expected date |
| `inbound_shipments` | `inbound_id` | order, receiving warehouse, dispatch time, receipt time if confirmed |
| `inbound_shipment_items` | `inbound_id`, `line_number` | the order line and the quantity |

Records are versioned by `updated_at` like the rest of the sources: a correction is a newer version
of the same key, and the newest wins whatever order deliveries arrive in. The sources cannot delete.
An item's key includes the order line number, so a delivery can be moved to another order (same line
number) but not to a different line number of the same order.

## Models

| Model | One row per |
|---|---|
| `dim_supplier` | supplier, current name |
| `fct_purchase_order_line` | purchase order line, current state |
| `fct_receipt_line` | inbound shipment item, current state |
| `mart_supplier_performance` | month of the first expected date, supplier, warehouse |
| `mart_outstanding_purchase_orders` | order line still awaiting goods |
| `mart_receiving_daily` | received date, receiving warehouse, supplier |
| `mart_purchasing_exceptions` | line or item, and kind of exception |

These are rebuilt in full on every build, so a correction leaves nothing on the order, supplier or
warehouse it moved away from. Receipts are summed to one row per order line before they meet the
line, so several deliveries do not multiply the ordered quantity.

## Business cases

| Case | Effect |
|---|---|
| Several deliveries | Received quantity is their sum. The line is partial if the first day's receipts were short of the commitment. |
| Late | Judged against the first expected date. |
| Early | On time. |
| Expected date changed | Both dates are kept and the changes counted. On-time still uses the first: the earlier of the first delivered and the earliest stamped. |
| Cancelled in full or part | Committed quantity is ordered less cancelled. A cancellation or quantity change dated after the first expected date does not change what was owed on that date. An order whose header stood cancelled on that date owes nothing, whatever its lines say; one reopened by then is owed again. |
| Short (order closed) | `short_quantity`; finished, not outstanding. |
| Over | `over_quantity`; fill rate counts no more than was committed. |
| Receipt never confirmed | Not received, and not short. Left out of the on-time rate if it left in time, and a closed line with any unconfirmed quantity is left out of the fill rate, even if part of it is known to be short. Listed once the first expected date has passed. |
| Sent to another warehouse | Kept on the receiving warehouse, listed as an exception. |
| Shipment header naming another order than its item | The item's order line is used; listed as an exception. |
| Duplicate or older record arriving again | No change. |
| Record that breaks the contract | Quarantined at load, as for every source (`cancelled_exceeds_ordered`, `received_before_dispatched`, unknown references). |

Quantities are never clamped or discarded to make them agree.

## Measures

Rates come from counts and sums in `mart_supplier_performance`, so they re-aggregate correctly.

| Measure | Definition | Grain |
|---|---|---|
| Due line | first expected date before the latest purchasing delivery's date, and something wanted on that date | order line |
| On-time rate | on-time / (on-time + late). On time: quantity wanted on the first expected date had arrived by it. Unconfirmed lines are in neither. | order line |
| Fill rate | received, capped at committed, / committed, over complete lines and lines closed short with nothing unconfirmed | units |
| Partial rate | lines whose first receipts were short of the commitment / lines with a receipt | order line |
| First-receipt lead time | first received date - order date | order line |
| Full-receipt lead time | date the commitment was reached - order date, lines that reached it | order line |
| Per-delivery lead time | received date - order date | `fct_receipt_line` |
| Outstanding | committed - received, open orders only | units |

## Limitations

- A genuine keying correction to a quantity made after the first expected date does not change
  whether the line is judged on time.
- A source that sends a version stamped in the past can still change what was owed. It cannot move the
  first expected date later through a delivery dated after the original, but a folder that sorts before
  the original's can: an earlier date, or on the same date an earlier name (`-fix10` sorts before
  `-fix2`). A source that rewrites a record without a new `updated_at` cannot be detected.
- A delivery with no purchasing changes carries no purchasing file, so it does not advance the
  purchasing date: on a quiet day, lines falling due are not yet judged or overdue.
- An order with no accepted line, or a shipment with no accepted item, appears nowhere.
- The dashboard date filter uses the first day of each expected month, so a range starting within a
  month leaves that month out of the supplier rates.

- Outstanding quantity ignores unconfirmed receipts, so it can overstate what is still coming.
- Lines of a cancelled order are not outstanding or short, whatever their cancelled quantity says.
- A month's on-time rate can change while its last lines are still unconfirmed.
- Supplier behaviour, lead times and seasonality are properties of the simulation.
