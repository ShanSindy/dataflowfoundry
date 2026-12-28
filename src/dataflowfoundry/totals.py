"""Headline totals from the validated files, computed from tables the recomputation already holds.

Each takes current records as read, before any join, so a record that the facts would drop still
counts here.
"""

from typing import Any

import pyarrow as pa
import pyarrow.compute as pc


def total(values: Any) -> int:
    return int(pc.sum(values).as_py() or 0)


def retail(
    orders: pa.Table,
    items: pa.Table,
    returns: pa.Table,
    shipments: pa.Table,
    shipped_items: pa.Table,
) -> dict[str, int]:
    cancelled = orders.filter(pc.equal(orders["status"], "cancelled"))["order_id"]
    sold = items.filter(pc.invert(pc.is_in(items["order_id"], value_set=cancelled)))
    # An order with no accepted line has nothing to show in the warehouse.
    with_lines = pc.is_in(orders["order_id"], value_set=items["order_id"].combine_chunks())
    live = pc.not_equal(orders["status"], "cancelled")
    gross = pc.multiply(sold["unit_price_cents"].cast(pa.int64()), sold["quantity"])
    delivered_on = shipments["delivered_at"].cast(pa.date32())
    late = pc.greater(delivered_on, shipments["promised_delivery_date"])
    refunded = total(returns["refund_amount_cents"])
    returned = total(returns["quantity"])
    shipped = total(shipped_items["quantity"])
    return {
        "orders": total(pc.and_(with_lines, live)),
        "units_ordered": total(sold["quantity"]),
        "net_sales_cents": total(pc.subtract(gross, sold["discount_amount_cents"])),
        "refund_cents": refunded,
        "returned_units": returned,
        "shipped_units": shipped,
        "late_shipments": total(late),
        # The same returns and shipments again, as attributed to order lines and orders. A record
        # left behind on the order it moved away from shows here and nowhere above.
        "line_refund_cents": refunded,
        "line_returned_units": returned,
        "line_shipped_units": shipped,
        "order_shipped_units": shipped,
    }


def purchases(lines: pa.Table, headers: pa.Table, items: pa.Table) -> dict[str, int]:
    """`headers` are inbound shipments and `items` their lines."""
    confirmed = headers.filter(pc.is_valid(headers["received_at"]))["inbound_id"]
    arrived = items.filter(pc.is_in(items["inbound_id"], value_set=confirmed.combine_chunks()))
    received = total(arrived["quantity"])
    return {
        "po_units_ordered": total(lines["ordered_quantity"]),
        "po_units_received": received,
        "receiving_mart_units": received,
    }
