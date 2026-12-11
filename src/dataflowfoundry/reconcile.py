"""Recompute headline totals from the validated Parquet files and compare with the warehouse.

This is a second implementation in a different language over a different copy of the data, so a
join that multiplies rows or an incremental run that misses a change shows up as a difference.
"""

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from dataflowfoundry.config import db_settings
from dataflowfoundry.contracts import BY_NAME
from dataflowfoundry.db import connect

Rows = list[dict[str, Any]]


def _latest(data: Path, deliveries: Iterable[str], entity: str) -> Rows:
    columns = BY_NAME[entity].key
    current: dict[tuple[Any, ...], dict[str, Any]] = {}
    for delivery_id in deliveries:
        path = data / "validated" / delivery_id / f"{entity}.parquet"
        if not path.exists():
            continue
        for row in pq.read_table(path).to_pylist():
            key = tuple(row[c] for c in columns)
            if key not in current or row["updated_at"] > current[key]["updated_at"]:
                current[key] = row
    return list(current.values())


def _from_files(data: Path, deliveries: list[str]) -> dict[str, int]:
    orders = _latest(data, deliveries, "orders")
    cancelled = {o["order_id"] for o in orders if o["status"] == "cancelled"}
    sold = [i for i in _latest(data, deliveries, "order_items") if i["order_id"] not in cancelled]
    returns = _latest(data, deliveries, "returns")
    shipments = _latest(data, deliveries, "shipments")
    snapshots = _latest(data, deliveries, "inventory_snapshots")
    return {
        "orders": len(orders) - len(cancelled),
        "units_ordered": sum(i["quantity"] for i in sold),
        "net_sales_cents": sum(
            i["unit_price_cents"] * i["quantity"] - i["discount_amount_cents"] for i in sold
        ),
        "refund_cents": sum(r["refund_amount_cents"] for r in returns),
        "returned_units": sum(r["quantity"] for r in returns),
        "shipped_units": sum(i["quantity"] for i in _latest(data, deliveries, "shipment_items")),
        "late_shipments": sum(
            bool(s["delivered_at"]) and s["delivered_at"].date() > s["promised_delivery_date"]
            for s in shipments
        ),
        "stockout_days": sum(s["on_hand"] == 0 for s in snapshots),
        "stock_units_moved": sum(
            m["quantity"] for m in _latest(data, deliveries, "inventory_movements")
        ),
    }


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
}


def reconcile(data: Path) -> dict[str, Any]:
    with connect(db_settings("transform")) as conn:
        deliveries = [
            row[0]
            for row in conn.execute(
                "SELECT delivery_id FROM ops.delivery WHERE state = 'loaded' ORDER BY load_seq"
            )
        ]
        accepted = conn.execute(
            "SELECT coalesce(sum(f.accepted_rows), 0) FROM ops.delivery_file f "
            "JOIN ops.delivery d USING (delivery_id) WHERE d.state = 'loaded'"
        ).fetchone()
        warehouse = {"validated_rows": int(accepted[0]) if accepted else 0}
        for name, query in _WAREHOUSE.items():
            row = conn.execute(query.encode()).fetchone()
            warehouse[name] = int(row[0] or 0) if row else 0
    source = _from_files(data, deliveries)
    # A lost or altered file can hide behind later versions of the same records, so count rows too.
    source["validated_rows"] = sum(
        pq.read_metadata(path).num_rows
        for delivery_id in deliveries
        for path in (data / "validated" / delivery_id).glob("*.parquet")
    )
    checks = {name: {"source": source[name], "warehouse": warehouse[name]} for name in source}
    return {
        "deliveries": len(deliveries),
        "checks": checks,
        "failed": [n for n, c in checks.items() if c["source"] != c["warehouse"]],
    }
