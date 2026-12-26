"""Compare every fact row, by its key, with the same row recomputed from the validated files.

Totals agree when a refund sits on the wrong line or stock under the wrong product. This rebuilds
who each figure belongs to, including the product cost in force at the time, in pyarrow rather than
SQL, and counts the rows that differ.

Queries here are built only from the names in this file; `schema` is never taken from input.
"""

import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from dataflowfoundry.versions import latest

_EXAMPLES = 5
_BEFORE_ANYTHING = -(2**62)
_DAY = 86_400

Expected = tuple[str, str, tuple[str, ...], pa.Table]  # check, fact table, key, rows


def _seconds(column: pa.ChunkedArray) -> pa.ChunkedArray:
    # Parquet has no second resolution: what was written as seconds is read back finer.
    return column.cast(pa.timestamp("s", tz="UTC")).cast(pa.int64())


def _utc_date(column: pa.ChunkedArray) -> pa.ChunkedArray:
    return column.cast(pa.date32(), safe=False)


def _cost_at(probes: pa.Table, versions: pa.Table, *, same_instant_applies: bool) -> pa.Table:
    """Add `unit_cost_cents`: the cost in force for each probe's `product_id` at its `at` second.

    A product's first version also covers all earlier time, as in `dim_product`. Probes and
    versions are sorted together, so each probe takes the cost of the version before it.
    """
    first = versions.group_by(["product_id"]).aggregate([("updated_at", "min")])
    versions = versions.join(first, keys="product_id")
    updated = _seconds(versions["updated_at"])
    is_first = pc.equal(versions["updated_at"], versions["updated_at_min"])
    priced = pa.table(
        {
            "product_id": versions["product_id"],
            "at": pc.if_else(is_first, _BEFORE_ANYTHING, updated),
            "_order": pa.repeat(0 if same_instant_applies else 1, versions.num_rows),
            "unit_cost_cents": versions["unit_cost_cents"],
        }
    )
    probes = probes.append_column(
        "_order", pa.repeat(1 if same_instant_applies else 0, probes.num_rows)
    )
    nothing = pa.nulls(probes.num_rows, pa.int64())
    priced = priced.append_column("_probe", pa.nulls(priced.num_rows, pa.int64()))
    probes = probes.append_column("_probe", pa.array(range(probes.num_rows), pa.int64()))
    unpriced = pa.table(
        {
            "product_id": probes["product_id"],
            "at": probes["at"],
            "_order": probes["_order"],
            "unit_cost_cents": nothing,
            "_probe": probes["_probe"],
        }
    )
    together = pa.concat_tables([priced, unpriced], promote_options="permissive").sort_by(
        [("product_id", "ascending"), ("at", "ascending"), ("_order", "ascending")]
    )
    filled = pc.fill_null_forward(together["unit_cost_cents"])
    together = together.set_column(
        together.schema.get_field_index("unit_cost_cents"), "unit_cost_cents", filled
    )
    costs = together.filter(pc.is_valid(together["_probe"])).select(["_probe", "unit_cost_cents"])
    return probes.join(costs, keys="_probe").drop_columns(["_probe", "_order", "at"])


def _sum_by(table: pa.Table, keys: list[str], column: str, name: str) -> pa.Table:
    totals = table.group_by(keys).aggregate([(column, "sum")])
    return totals.rename_columns([name if c == f"{column}_sum" else c for c in totals.column_names])


def _zero_if_missing(table: pa.Table, name: str) -> pa.Table:
    index = table.schema.get_field_index(name)
    return table.set_column(index, name, pc.fill_null(table[name], 0))


def _expected(data: Path, deliveries: list[str]) -> Iterator[Expected]:
    """One fact at a time, so only one is held in memory."""

    def current(entity: str, *columns: str) -> pa.Table:
        return latest(data, deliveries, entity, columns)

    warehouses = current("warehouses", "region_id").select(["warehouse_id", "region_id"])
    versions = _product_versions(data, deliveries)
    orders = current(
        "orders", "customer_id", "warehouse_id", "ordered_at", "promised_ship_date", "status"
    )
    orders = pa.table(
        {
            "order_id": orders["order_id"],
            "customer_id": orders["customer_id"],
            "warehouse_id": orders["warehouse_id"],
            "order_date": _utc_date(orders["ordered_at"]),
            "at": _seconds(orders["ordered_at"]),
            "promised_ship_date": orders["promised_ship_date"],
            "is_cancelled": pc.equal(orders["status"], "cancelled"),
        }
    ).join(warehouses, keys="warehouse_id", join_type="inner")
    items = current(
        "order_items", "product_id", "quantity", "unit_price_cents", "discount_amount_cents"
    )
    shipped_items = current("shipment_items", "order_id", "quantity")
    returns = current(
        "returns", "order_id", "line_number", "quantity", "refund_amount_cents", "returned_at"
    )

    line_key = ["order_id", "line_number"]
    gross = pc.multiply(items["unit_price_cents"], items["quantity"])
    lines = pa.table(
        {
            "order_id": items["order_id"],
            "line_number": items["line_number"],
            "product_id": items["product_id"],
            "quantity": items["quantity"],
            "net_cents": pc.subtract(gross, items["discount_amount_cents"]),
        }
    ).join(orders, keys="order_id", join_type="inner")
    lines = _cost_at(lines, versions, same_instant_applies=True)
    lines = lines.join(
        _sum_by(shipped_items, line_key, "quantity", "shipped_quantity"), keys=line_key
    )
    returned = _sum_by(returns, line_key, "quantity", "returned_quantity")
    refunded = _sum_by(returns, line_key, "refund_amount_cents", "refund_cents")
    lines = lines.join(returned, keys=line_key).join(refunded, keys=line_key)
    for name in ("shipped_quantity", "returned_quantity", "refund_cents"):
        lines = _zero_if_missing(lines, name)
    yield "order_line_attribution", "fct_order_line", tuple(line_key), lines.select(
        [*line_key, "order_date", "customer_id", "product_id", "warehouse_id", "region_id",
         "is_cancelled", "quantity", "net_cents", "unit_cost_cents", "shipped_quantity",
         "returned_quantity", "refund_cents"]
    )  # fmt: skip

    ordered = _sum_by(items, ["order_id"], "quantity", "ordered_units")
    fulfilment = orders.join(ordered, keys="order_id", join_type="inner").join(
        _sum_by(shipped_items, ["order_id"], "quantity", "shipped_units"), keys="order_id"
    )
    fulfilment = _zero_if_missing(fulfilment, "shipped_units")
    yield "order_attribution", "fct_order_fulfillment", ("order_id",), fulfilment.select(
        ["order_id", "order_date", "warehouse_id", "region_id", "is_cancelled",
         "promised_ship_date", "ordered_units", "shipped_units"]
    )  # fmt: skip
    del fulfilment, orders, ordered

    shipments = current(
        "shipments", "order_id", "warehouse_id", "carrier", "shipped_at",
        "promised_delivery_date", "delivered_at",
    )  # fmt: skip
    delivered = _utc_date(shipments["delivered_at"])
    late = pc.fill_null(pc.greater(delivered, shipments["promised_delivery_date"]), False)
    parcels = pa.table(
        {
            "shipment_id": shipments["shipment_id"],
            "order_id": shipments["order_id"],
            "warehouse_id": shipments["warehouse_id"],
            "carrier": shipments["carrier"],
            "shipped_date": _utc_date(shipments["shipped_at"]),
            "delivered_date": delivered,
            "is_late": late,
        }
    ).join(warehouses, keys="warehouse_id", join_type="inner")
    parcels = parcels.join(
        _sum_by(shipped_items, ["shipment_id"], "quantity", "units"), keys="shipment_id"
    )
    yield (
        "shipment_attribution",
        "fct_shipment",
        ("shipment_id",),
        _zero_if_missing(parcels, "units"),
    )
    del parcels, shipments, shipped_items

    parents = lines.select([*line_key, "product_id", "warehouse_id", "region_id"])
    returned_lines = pa.table(
        {
            "return_id": returns["return_id"],
            "order_id": returns["order_id"],
            "line_number": returns["line_number"],
            "returned_date": _utc_date(returns["returned_at"]),
            "quantity": returns["quantity"],
            "refund_cents": returns["refund_amount_cents"],
        }
    ).join(parents, keys=line_key, join_type="inner")
    yield "return_attribution", "fct_return", ("return_id",), returned_lines
    del returned_lines, parents, lines, items, returns

    moves = current("inventory_movements", "warehouse_id", "product_id", "quantity", "occurred_at")
    yield (
        "movement_attribution",
        "fct_inventory_movement",
        ("movement_id",),
        pa.table(
            {
                "movement_id": moves["movement_id"],
                "warehouse_id": moves["warehouse_id"],
                "product_id": moves["product_id"],
                "occurred_date": _utc_date(moves["occurred_at"]),
                "quantity": moves["quantity"],
            }
        ),
    )
    del moves

    stock = current("inventory_snapshots", "on_hand")
    midnight = stock["snapshot_date"].cast(pa.int32()).cast(pa.int64())
    stock_key = ["snapshot_date", "warehouse_id", "product_id"]
    end_of_day = pc.multiply(pc.add(midnight, 1), _DAY)
    stock = stock.select([*stock_key, "on_hand"]).append_column("at", end_of_day)
    stock = _cost_at(stock, versions, same_instant_applies=False)
    value = pc.multiply(stock["on_hand"], stock["unit_cost_cents"])
    yield (
        "snapshot_attribution",
        "fct_inventory_snapshot",
        tuple(stock_key),
        stock.select([*stock_key, "on_hand"]).append_column("value_cents", value),
    )


def _product_versions(data: Path, deliveries: list[str]) -> pa.Table:
    """Every version of every product, not only the current one."""
    tables = []
    for delivery_id in deliveries:
        path = data / "validated" / delivery_id / "products.parquet"
        if path.exists():
            tables.append(
                pq.read_table(path, columns=["product_id", "unit_cost_cents", "updated_at"])
            )
    if not tables:
        return latest(data, [], "products", ("unit_cost_cents",))
    return pa.concat_tables(tables)


def _warehouse_rows(conn: psycopg.Connection, query: str, schema: pa.Schema) -> pa.Table:
    """Read a query as columns, without making a Python object of every value."""
    buffer = io.BytesIO()
    statement = f"COPY ({query}) TO STDOUT (FORMAT csv, HEADER)".encode()
    with conn.cursor() as cursor, cursor.copy(statement) as copy:
        for chunk in copy:
            buffer.write(chunk)
    options = pacsv.ConvertOptions(
        column_types=schema, true_values=["t"], false_values=["f"], strings_can_be_null=True
    )
    return pacsv.read_csv(pa.BufferReader(buffer.getbuffer()), convert_options=options)


def _as_text(table: pa.Table) -> pa.ChunkedArray:
    """Each row as one string, so whole rows can be matched."""
    columns = [table[name].cast(pa.string()) for name in table.column_names]
    return pc.binary_join_element_wise(*columns, "|", null_handling="replace", null_replacement="~")


def _compare(expected: pa.Table, actual: pa.Table, key: tuple[str, ...]) -> dict[str, Any]:
    wanted, found = _as_text(expected), _as_text(actual)
    missing = expected.filter(pc.invert(pc.is_in(wanted, value_set=found.combine_chunks())))
    unexpected = actual.filter(pc.invert(pc.is_in(found, value_set=wanted.combine_chunks())))
    repeated = actual.num_rows - len(pc.unique(found))
    examples: list[str] = []
    for table in (missing, unexpected):
        for row in table.select(list(key)).slice(0, _EXAMPLES).to_pylist():
            name = "/".join(str(value) for value in row.values())
            if name not in examples:
                examples.append(name)
    # A row that differs is both missing and unexpected; count it once.
    wrong = max(missing.num_rows, unexpected.num_rows) + repeated
    return {"source": 0, "warehouse": wrong, "examples": examples[:_EXAMPLES]}


def attribution(
    conn: psycopg.Connection,
    data: Path,
    deliveries: list[str],
    schema: str,
) -> dict[str, dict[str, Any]]:
    """For each fact: how many rows differ from the files (0 expected), with some of their keys."""
    checks = {}
    for check, table, key, rows in _expected(data, deliveries):
        columns = ", ".join(rows.column_names)
        query = f"SELECT {columns} FROM {schema}.{table}"  # noqa: S608
        checks[check] = _compare(rows, _warehouse_rows(conn, query, rows.schema), key)
    return checks
