"""Recompute headline totals from the validated Parquet files and compare with the warehouse.

This is a second implementation in a different language over a different copy of the data, so a
join that multiplies rows or an incremental run that misses a change shows up as a difference.
Totals can agree while figures sit in the wrong place, so `attribution` also compares every fact
row by its key.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pyarrow.parquet as pq

from dataflowfoundry import attribution
from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect

_WAREHOUSE = {
    "orders": "SELECT count(DISTINCT order_id) FROM marts.fct_order_line WHERE NOT is_cancelled",
    "units_ordered": "SELECT sum(quantity) FROM marts.fct_order_line WHERE NOT is_cancelled",
    "net_sales_cents": "SELECT sum(net_cents) FROM marts.fct_order_line WHERE NOT is_cancelled",
    "refund_cents": "SELECT sum(refund_cents) FROM marts.mart_daily_sales",
    "returned_units": "SELECT sum(quantity) FROM marts.fct_return",
    "shipped_units": "SELECT sum(units) FROM marts.fct_shipment",
    "late_shipments": "SELECT sum(shipments_late) FROM marts.mart_shipping_daily",
    "stockout_days": "SELECT sum(products_out_of_stock) FROM marts.mart_inventory_daily",
    "stock_units_moved": "SELECT sum(quantity) FROM marts.fct_inventory_movement",
    "line_refund_cents": "SELECT sum(refund_cents) FROM marts.fct_order_line",
    "line_returned_units": "SELECT sum(returned_quantity) FROM marts.fct_order_line",
    "line_shipped_units": "SELECT sum(shipped_quantity) FROM marts.fct_order_line",
    "order_shipped_units": "SELECT sum(shipped_units) FROM marts.fct_order_fulfillment",
    "po_units_ordered": "SELECT sum(ordered_quantity) FROM marts.fct_purchase_order_line",
    "po_units_received": "SELECT sum(received_quantity) FROM marts.fct_purchase_order_line",
    "receiving_mart_units": "SELECT sum(units_received) FROM marts.mart_receiving_daily",
}


@dataclass(frozen=True)
class FromFiles:
    """Everything a check needs that does not depend on what was built."""

    deliveries: int
    totals: dict[str, int]
    facts: list[attribution.Staged]  # temporary tables on the connection that prepared them


def prepare(
    conn: psycopg.Connection, data: Path, stopped: Callable[[], bool] = lambda: False
) -> FromFiles:
    """Recompute from the files. The caller holds the load lock, so the deliveries are settled.

    Once `stopped` answers true, gives up at the next batch with `attribution.Stopped`.
    """
    deliveries = [
        row[0]
        for row in conn.execute(
            "SELECT delivery_id FROM ops.delivery WHERE state = 'loaded' ORDER BY load_seq"
        )
    ]
    found: dict[str, int] = {}
    facts = attribution.stage(conn, data, deliveries, found, stopped)
    # Every total with a warehouse query must have been computed: a missing one is an error here.
    totals = {name: found[name] for name in _WAREHOUSE}
    # A lost or altered file can hide behind later versions of the same records, so count rows too.
    totals["validated_rows"] = sum(
        pq.read_metadata(path).num_rows
        for delivery_id in deliveries
        for path in (data / "validated" / delivery_id).glob("*.parquet")
    )
    return FromFiles(len(deliveries), totals, facts)


def compare(conn: psycopg.Connection, files: FromFiles, schema: str) -> dict[str, Any]:
    """Hold the models in `schema` against `files`, on the connection that prepared them."""
    accepted = conn.execute(
        "SELECT coalesce(sum(f.accepted_rows), 0) FROM ops.delivery_file f "
        "JOIN ops.delivery d USING (delivery_id) WHERE d.state = 'loaded'"
    ).fetchone()
    warehouse = {"validated_rows": int(accepted[0]) if accepted else 0}
    for name, query in _WAREHOUSE.items():
        row = conn.execute(query.replace("marts.", f"{schema}.").encode()).fetchone()
        warehouse[name] = int(row[0] or 0) if row else 0
    checks: dict[str, dict[str, Any]] = {
        name: {"source": files.totals[name], "warehouse": warehouse[name]} for name in files.totals
    }
    checks.update(attribution.compare(conn, files.facts, schema))
    return {
        "deliveries": files.deliveries,
        "checks": checks,
        "failed": [n for n, c in checks.items() if c["source"] != c["warehouse"]],
    }


def reconcile(data: Path, *, schema: str = "marts") -> dict[str, Any]:
    """Compare the models in `schema` with the files. `schema` is never taken from input."""
    with connect(db_settings("transform"), autocommit=True) as conn:
        return compare(conn, prepare(conn, data), schema)
