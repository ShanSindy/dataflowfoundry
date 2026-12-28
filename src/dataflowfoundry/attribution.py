"""Compare every fact row, and three purchasing marts, with rows recomputed from the files.

Totals agree when a refund sits on the wrong line or stock under the wrong product. This rebuilds
every column of every fact (except the build's own watermark) in pyarrow rather than SQL, including
the product version in force at the time. The database only does the matching: the recomputed rows
are copied into temporary tables and compared as bags of rows, so Python never holds the
warehouse's rows. Recomputing needs only the files, so it can run while a build is still going.

Queries here are built only from the names in this file; `schema` is never taken from input.
"""

import hashlib
import io
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from dataflowfoundry import totals
from dataflowfoundry.purchase_attribution import (
    LINE_KEY,
    data_through,
    exceptions,
    outstanding,
    performance,
    purchasing,
)
from dataflowfoundry.versions import latest

_EXAMPLES = 5
_BATCH = 100_000
_BEFORE_ANYTHING = -(2**62)
_DAY = 86_400
_SQL_TYPES = {pa.int64(): "bigint", pa.string(): "text", pa.bool_(): "boolean", pa.date32(): "date"}
# How a warehouse column is read where it is not simply itself: times as epoch seconds and hours
# as hundredths, so both sides are exact integers.
_READ_AS = {
    **{
        name: f"extract(epoch from {name})::bigint"
        for name in (
            "ordered_at",
            "occurred_at",
            "first_shipped_at",
            "completed_at",
            "shipped_at",
            "delivered_at",
        )
    },
    "fulfillment_hours": "(fulfillment_hours * 100)::bigint",
    "transit_hours": "(transit_hours * 100)::bigint",
}

Expected = tuple[str, str, tuple[str, ...], pa.Table]  # check, fact table, key, rows


def _seconds(column: pa.ChunkedArray) -> pa.ChunkedArray:
    # Parquet has no second resolution: what was written as seconds is read back finer.
    return column.cast(pa.timestamp("s", tz="UTC")).cast(pa.int64())


def _utc_date(column: pa.ChunkedArray) -> pa.ChunkedArray:
    return column.cast(pa.date32(), safe=False)


def _centihours(start: pa.ChunkedArray, end: pa.ChunkedArray) -> pa.ChunkedArray:
    """Hours between two epoch seconds, times 100, rounded half away from zero like PostgreSQL."""
    seconds = pc.subtract(end, start)
    magnitude = pc.divide(pc.add(pc.multiply(pc.abs(seconds), 100), 1800), 3600)
    return pc.multiply(pc.sign(seconds).cast(pa.int64()), magnitude)


def _priced(probes: pa.Table, versions: pa.Table, *, same_instant_applies: bool) -> pa.Table:
    """Add the product version in force for each probe's `product_id` at its `at` second.

    A product's first version also covers all earlier time, as in `dim_product`. Probes and
    versions are sorted together, so each probe takes the version before it.
    """
    first = versions.group_by(["product_id"]).aggregate([("updated_at", "min")])
    versions = versions.join(first, keys="product_id")
    is_first = pc.equal(versions["updated_at"], versions["updated_at_min"])
    rows = versions.num_rows
    priced = pa.table(
        {
            "product_id": versions["product_id"],
            "at": pc.if_else(is_first, _BEFORE_ANYTHING, _seconds(versions["updated_at"])),
            "_order": pa.repeat(0 if same_instant_applies else 1, rows),
            "_version": pa.array(range(rows), pa.int64()),
            "_probe": pa.nulls(rows, pa.int64()),
        }
    )
    count = probes.num_rows
    probes = probes.append_column("_probe", pa.array(range(count), pa.int64()))
    unpriced = pa.table(
        {
            "product_id": probes["product_id"],
            "at": probes["at"],
            "_order": pa.repeat(1 if same_instant_applies else 0, count),
            "_version": pa.nulls(count, pa.int64()),
            "_probe": probes["_probe"],
        }
    )
    together = pa.concat_tables([priced, unpriced], promote_options="permissive").sort_by(
        [("product_id", "ascending"), ("at", "ascending"), ("_order", "ascending")]
    )
    filled = pc.fill_null_forward(together["_version"])
    together = together.set_column(together.schema.get_field_index("_version"), "_version", filled)
    found = together.filter(pc.is_valid(together["_probe"])).select(["_probe", "_version"])
    matched = probes.join(found, keys="_probe")
    version = matched["_version"]
    for name in ("unit_cost_cents", "product_key"):
        matched = matched.append_column(name, versions[name].take(version))
    return matched.drop_columns(["_probe", "_version", "at"])


def _sum_by(table: pa.Table, keys: list[str], column: str, name: str) -> pa.Table:
    totals = table.group_by(keys).aggregate([(column, "sum")])
    return totals.rename_columns([name if c == f"{column}_sum" else c for c in totals.column_names])


def _zero_if_missing(table: pa.Table, name: str) -> pa.Table:
    index = table.schema.get_field_index(name)
    return table.set_column(index, name, pc.fill_null(table[name], 0))


def _expected(data: Path, deliveries: list[str], found: dict[str, int]) -> Iterator[Expected]:
    """One fact at a time, so only one is held in memory. Puts the file totals in `found`."""

    def current(entity: str, *columns: str) -> pa.Table:
        return latest(data, deliveries, entity, columns)

    warehouses = current("warehouses", "region_id").select(["warehouse_id", "region_id"])
    versions = _product_versions(data, deliveries)
    orders = current(
        "orders", "customer_id", "warehouse_id", "ordered_at", "promised_ship_date", "status"
    )
    as_read = orders
    orders = pa.table(
        {
            "order_id": orders["order_id"],
            "customer_id": orders["customer_id"],
            "warehouse_id": orders["warehouse_id"],
            "order_date": _utc_date(orders["ordered_at"]),
            "ordered_at": _seconds(orders["ordered_at"]),
            "promised_ship_date": orders["promised_ship_date"],
            "order_status": orders["status"],
            "is_cancelled": pc.equal(orders["status"], "cancelled"),
        }
    ).join(warehouses, keys="warehouse_id", join_type="inner")
    items = current(
        "order_items", "product_id", "quantity", "unit_price_cents", "discount_amount_cents"
    )
    shipped_items = current("shipment_items", "order_id", "quantity")
    returns = current(
        "returns", "order_id", "line_number", "quantity", "refund_amount_cents", "returned_at",
        "reason",
    )  # fmt: skip
    shipments = current(
        "shipments", "order_id", "warehouse_id", "carrier", "shipped_at",
        "promised_delivery_date", "delivered_at",
    )  # fmt: skip
    found.update(totals.retail(as_read, items, returns, shipments, shipped_items))
    del as_read

    line_key = ["order_id", "line_number"]
    gross = pc.multiply(items["unit_price_cents"], items["quantity"])
    lines = pa.table(
        {
            "order_id": items["order_id"],
            "line_number": items["line_number"],
            "product_id": items["product_id"],
            "quantity": items["quantity"],
            "unit_price_cents": items["unit_price_cents"],
            "gross_cents": gross,
            "discount_cents": items["discount_amount_cents"],
            "net_cents": pc.subtract(gross, items["discount_amount_cents"]),
        }
    ).join(orders, keys="order_id", join_type="inner")
    lines = lines.append_column("at", lines["ordered_at"])
    lines = _priced(lines, versions, same_instant_applies=True)
    lines = lines.join(
        _sum_by(shipped_items, line_key, "quantity", "shipped_quantity"), keys=line_key
    )
    returned = _sum_by(returns, line_key, "quantity", "returned_quantity")
    refunded = _sum_by(returns, line_key, "refund_amount_cents", "refund_cents")
    lines = lines.join(returned, keys=line_key).join(refunded, keys=line_key)
    for name in ("shipped_quantity", "returned_quantity", "refund_cents"):
        lines = _zero_if_missing(lines, name)
    cogs = pc.multiply(lines["shipped_quantity"], lines["unit_cost_cents"])
    lines = lines.append_column("cogs_cents", cogs)
    yield "order_line_attribution", "fct_order_line", tuple(line_key), lines.select(
        [*line_key, "order_date", "ordered_at", "customer_id", "warehouse_id", "region_id",
         "product_id", "product_key", "order_status", "is_cancelled", "quantity",
         "unit_price_cents", "gross_cents", "discount_cents", "net_cents", "unit_cost_cents",
         "shipped_quantity", "cogs_cents", "returned_quantity", "refund_cents"]
    )  # fmt: skip

    ordered = _sum_by(items, ["order_id"], "quantity", "ordered_units")
    fulfilment = orders.join(ordered, keys="order_id", join_type="inner").join(
        _sum_by(shipped_items, ["order_id"], "quantity", "shipped_units"), keys="order_id"
    )
    fulfilment = _zero_if_missing(fulfilment, "shipped_units")
    times = shipments.group_by(["order_id"]).aggregate(
        [("shipped_at", "min"), ("shipped_at", "max")]
    )
    times = pa.table(
        {
            "order_id": times["order_id"],
            "first_shipped_at": _seconds(times["shipped_at_min"]),
            "last_shipped_at": _seconds(times["shipped_at_max"]),
        }
    )
    fulfilment = fulfilment.join(times, keys="order_id")
    complete = pc.and_(
        pc.invert(fulfilment["is_cancelled"]),
        pc.greater_equal(fulfilment["shipped_units"], fulfilment["ordered_units"]),
    )
    completed = pc.if_else(complete, fulfilment["last_shipped_at"], pa.scalar(None, pa.int64()))
    completed_date = completed.cast(pa.timestamp("s", tz="UTC")).cast(pa.date32(), safe=False)
    on_time = pc.less_equal(completed_date, fulfilment["promised_ship_date"])
    fulfilment = (
        fulfilment.append_column("completed_at", completed)
        .append_column("fulfillment_hours", _centihours(fulfilment["ordered_at"], completed))
        .append_column("is_on_time", pc.fill_null(on_time, False))
    )
    yield "order_attribution", "fct_order_fulfillment", ("order_id",), fulfilment.select(
        ["order_id", "order_date", "ordered_at", "promised_ship_date", "warehouse_id", "region_id",
         "is_cancelled", "ordered_units", "shipped_units", "first_shipped_at", "completed_at",
         "fulfillment_hours", "is_on_time"]
    )  # fmt: skip
    del fulfilment, orders, ordered, times

    shipped_at, delivered_at = (
        _seconds(shipments["shipped_at"]),
        _seconds(shipments["delivered_at"]),
    )
    delivered_date = _utc_date(shipments["delivered_at"])
    late = pc.greater(delivered_date, shipments["promised_delivery_date"])
    parcels = pa.table(
        {
            "shipment_id": shipments["shipment_id"],
            "order_id": shipments["order_id"],
            "warehouse_id": shipments["warehouse_id"],
            "carrier": shipments["carrier"],
            "shipped_at": shipped_at,
            "shipped_date": _utc_date(shipments["shipped_at"]),
            "promised_delivery_date": shipments["promised_delivery_date"],
            "delivered_at": delivered_at,
            "delivered_date": delivered_date,
            "is_delivered": pc.is_valid(delivered_at),
            "is_late": pc.fill_null(late, False),
            "transit_hours": _centihours(shipped_at, delivered_at),
        }
    ).join(warehouses, keys="warehouse_id", join_type="inner")
    parcels = parcels.join(
        _sum_by(shipped_items, ["shipment_id"], "quantity", "units"), keys="shipment_id"
    )
    parcels = _zero_if_missing(parcels, "units")
    yield "shipment_attribution", "fct_shipment", ("shipment_id",), parcels
    del parcels, shipments, shipped_items

    parents = lines.select(
        [*line_key, "product_id", "product_key", "warehouse_id", "region_id", "order_date"]
    )
    returned_lines = pa.table(
        {
            "return_id": returns["return_id"],
            "order_id": returns["order_id"],
            "line_number": returns["line_number"],
            "returned_date": _utc_date(returns["returned_at"]),
            "quantity": returns["quantity"],
            "refund_cents": returns["refund_amount_cents"],
            "reason": returns["reason"],
        }
    ).join(parents, keys=line_key, join_type="inner")
    yield "return_attribution", "fct_return", ("return_id",), returned_lines
    del returned_lines, parents, lines, items, returns

    moves = current(
        "inventory_movements", "warehouse_id", "product_id", "movement_type", "quantity",
        "occurred_at",
    )  # fmt: skip
    found["stock_units_moved"] = totals.total(moves["quantity"])
    yield (
        "movement_attribution",
        "fct_inventory_movement",
        ("movement_id",),
        pa.table(
            {
                "movement_id": moves["movement_id"],
                "warehouse_id": moves["warehouse_id"],
                "product_id": moves["product_id"],
                "movement_type": moves["movement_type"],
                "occurred_date": _utc_date(moves["occurred_at"]),
                "occurred_at": _seconds(moves["occurred_at"]),
                "quantity": moves["quantity"],
            }
        ),
    )
    del moves

    stock = current("inventory_snapshots", "on_hand")
    found["stockout_days"] = totals.total(pc.equal(stock["on_hand"], 0))
    midnight = stock["snapshot_date"].cast(pa.int32()).cast(pa.int64())
    stock_key = ["snapshot_date", "warehouse_id", "product_id"]
    end_of_day = pc.multiply(pc.add(midnight, 1), _DAY)
    stock = stock.select([*stock_key, "on_hand"]).append_column("at", end_of_day)
    stock = _priced(stock, versions, same_instant_applies=False)
    value = pc.multiply(stock["on_hand"], stock["unit_cost_cents"])
    stock = stock.append_column("value_cents", value)
    stock = stock.append_column("is_stockout", pc.equal(stock["on_hand"], 0))
    yield (
        "snapshot_attribution",
        "fct_inventory_snapshot",
        tuple(stock_key),
        stock.select([*stock_key, "product_key", "on_hand", "is_stockout", "value_cents"]),
    )

    del stock

    yield from _purchasing(data, deliveries, warehouses, versions, found)


def _purchasing(
    data: Path,
    deliveries: list[str],
    warehouses: pa.Table,
    versions: pa.Table,
    found: dict[str, int],
) -> Iterator[Expected]:
    suppliers, places = (
        latest(data, deliveries, entity, (name,)).select([key_column, name])
        for entity, key_column, name in (
            ("suppliers", "supplier_id", "supplier_name"),
            ("warehouses", "warehouse_id", "warehouse_name"),
        )
    )

    def named(rows: pa.Table) -> pa.Table:
        rows = rows.join(suppliers, keys="supplier_id", join_type="inner")
        return rows.join(places, keys="warehouse_id", join_type="inner")

    for lines, items in purchasing(data, deliveries, warehouses, found):
        lines = lines.append_column("at", _seconds(lines["ordered_at"]))
        lines = _priced(lines, versions, same_instant_applies=True)
        lines = lines.rename_columns(
            [
                {"status": "po_status", "expected_date": "current_expected_date"}.get(name, name)
                for name in lines.column_names
            ]
        )
        yield "purchase_line_attribution", "fct_purchase_order_line", tuple(LINE_KEY), lines.select(
            [*LINE_KEY, "supplier_id", "warehouse_id", "region_id", "product_id", "product_key",
             "ordered_date", "po_status", "original_expected_date", "current_expected_date",
             "expected_revisions", "ordered_quantity", "cancelled_quantity",
             "committed_quantity", "due_quantity", "received_quantity",
             "received_by_original_date", "unconfirmed_quantity", "unconfirmed_by_original_date",
             "outstanding_quantity", "short_quantity", "over_quantity", "first_received_date",
             "first_received_quantity", "last_received_date", "fulfilled_date", "line_state"]
        )  # fmt: skip

        parents = lines.select(
            [*LINE_KEY, "supplier_id", "warehouse_id", "product_id", "ordered_date",
             "original_expected_date"]
        )  # fmt: skip
        parents = parents.rename_columns(
            [
                "ordered_warehouse_id" if name == "warehouse_id" else name
                for name in parents.column_names
            ]
        )
        receipts = items.join(parents, keys=LINE_KEY, join_type="inner")
        receipts = receipts.append_column(
            "header_names_other_order", pc.not_equal(receipts["header_po_id"], receipts["po_id"])
        )
        receipts = receipts.rename_columns(
            [
                "warehouse_id" if name == "received_warehouse_id" else name
                for name in receipts.column_names
            ]
        ).join(warehouses, keys="warehouse_id", join_type="inner")
        mart_key = ("expected_month", "supplier_id", "warehouse_id")
        as_of = data_through(data, deliveries)
        measures = named(performance(lines, as_of))
        yield "performance_attribution", "mart_supplier_performance", mart_key, measures
        waiting = named(lines).join(_product_names(versions), keys="product_key", join_type="inner")
        yield (
            "outstanding_attribution",
            "mart_outstanding_purchase_orders",
            tuple(LINE_KEY),
            outstanding(waiting, as_of),
        )

        key = ("inbound_id", "line_number")
        yield "receipt_attribution", "fct_receipt_line", key, receipts.select(
            [*key, "po_id", "supplier_id", "warehouse_id", "ordered_warehouse_id", "region_id",
             "product_id", "ordered_date", "original_expected_date", "dispatched_date",
             "received_date", "quantity", "header_names_other_order"]
        )  # fmt: skip
        listed = named(exceptions(lines, receipts, as_of))
        found_key = ("exception", *LINE_KEY)
        yield "exception_attribution", "mart_purchasing_exceptions", found_key, listed


def _product_names(versions: pa.Table) -> pa.Table:
    """One name for each product key; a version delivered twice keeps its first."""
    versions = versions.append_column("_row", pa.array(range(versions.num_rows), pa.int64()))
    first = versions.group_by(["product_key"]).aggregate([("_row", "min")])["_row_min"]
    return versions.take(first).select(["product_key", "product_name"])


def _product_versions(data: Path, deliveries: list[str]) -> pa.Table:
    """Every version of every product, with the key `dim_product` gives it."""
    columns = ["product_id", "product_name", "unit_cost_cents", "updated_at"]
    tables = [
        pq.read_table(path, columns=columns)
        for delivery_id in deliveries
        if (path := data / "validated" / delivery_id / "products.parquet").exists()
    ]
    if not tables:
        tables = [latest(data, [], "products", ("product_name", "unit_cost_cents")).select(columns)]
    versions = pa.concat_tables(tables)
    keys = [
        hashlib.md5(f"{product}|{second}".encode(), usedforsecurity=False).hexdigest()
        for product, second in zip(
            versions["product_id"].to_pylist(),
            _seconds(versions["updated_at"]).to_pylist(),
            strict=True,
        )
    ]
    return versions.append_column("product_key", pa.array(keys, pa.string()))


class Stopped(Exception):
    """The caller no longer wants the recomputation."""


def _copy_in(
    conn: psycopg.Connection, rows: pa.Table, into: str, stopped: Callable[[], bool]
) -> None:
    """Put recomputed rows in a temporary table, a batch at a time."""
    columns = ", ".join(f"{f.name} {_SQL_TYPES[f.type]}" for f in rows.schema)
    conn.execute(f"DROP TABLE IF EXISTS pg_temp.{into}".encode())
    conn.execute(f"CREATE TEMP TABLE {into} ({columns})".encode())
    names = ", ".join(rows.column_names)
    statement = f"COPY {into} ({names}) FROM STDIN (FORMAT csv)".encode()
    options = pacsv.WriteOptions(include_header=False)
    with conn.cursor() as cursor, cursor.copy(statement) as copy:
        for batch in rows.to_batches(max_chunksize=_BATCH):
            if stopped():
                raise Stopped  # leaving the copy block tells the server to abandon it
            buffer = io.BytesIO()
            pacsv.write_csv(batch, buffer, write_options=options)
            copy.write(buffer.getvalue())
    conn.execute(f"ANALYZE {into}".encode())


def _compare(
    conn: psycopg.Connection,
    table: str,
    key: tuple[str, ...],
    columns: list[str],
    recomputed: str,
) -> dict[str, Any]:
    """The difference between two bags of rows, in both directions, in one pass over each.

    Recomputed rows count +1 and published rows -1; identical rows are grouped, nulls with nulls,
    as `EXCEPT` groups them. A group that does not sum to zero is that many rows missing from the
    warehouse (above zero) or unexpected in it (below), which is what `EXCEPT ALL` each way counts.
    """
    names = ", ".join(columns)
    keys = ", ".join(key)
    read = ", ".join(_READ_AS.get(name, name) + f" AS {name}" for name in columns)
    query = f"""
        WITH difference AS (
            SELECT {names}, sum(side) AS surplus
            FROM (
                SELECT {names}, 1 AS side FROM {recomputed}
                UNION ALL
                SELECT {read}, -1 FROM {table}
            ) AS both_sides
            GROUP BY {names}
            HAVING sum(side) <> 0
        ), ranked AS (
            SELECT
                surplus > 0 AS is_missing,
                {keys},
                sum(abs(surplus)) OVER (PARTITION BY surplus > 0) AS rows_on_this_side,
                row_number() OVER (PARTITION BY surplus > 0 ORDER BY {keys}) AS place
            FROM difference
        )
        SELECT is_missing, rows_on_this_side, {keys} FROM ranked
        WHERE place <= {_EXAMPLES}
        ORDER BY is_missing DESC, place
    """  # noqa: S608
    examples: list[str] = []
    counts = {True: 0, False: 0}
    for is_missing, count, *values in conn.execute(query.encode()).fetchall():
        counts[is_missing] = int(count)
        name = "/".join(str(value) for value in values)
        if name not in examples:
            examples.append(name)
    # A row that differs is both missing and unexpected; count it once.
    return {"source": 0, "warehouse": max(counts.values()), "examples": examples[:_EXAMPLES]}


Staged = tuple[str, str, tuple[str, ...], list[str], str]  # check, table, key, columns, temp table


def stage(
    conn: psycopg.Connection,
    data: Path,
    deliveries: list[str],
    found: dict[str, int],
    stopped: Callable[[], bool],
) -> list[Staged]:
    """Recompute every fact from the files into temporary tables, and the file totals into `found`.

    Reads nothing from a build.
    """
    staged = []
    for check, table, key, rows in _expected(data, deliveries, found):
        recomputed = f"recomputed_{check}"
        _copy_in(conn, rows, recomputed, stopped)
        staged.append((check, table, key, rows.column_names, recomputed))
    return staged


def compare(
    conn: psycopg.Connection, staged: list[Staged], schema: str
) -> dict[str, dict[str, Any]]:
    """For each fact: how many rows differ from the files (0 expected), with some of their keys."""
    checks = {}
    with conn.transaction():
        # Grouping the largest fact takes under 200 MB; at the 4 MB default it spills to disk.
        conn.execute("SET LOCAL work_mem = '256MB'")
        for check, table, key, columns, recomputed in staged:
            checks[check] = _compare(conn, f"{schema}.{table}", key, columns, recomputed)
    return checks
