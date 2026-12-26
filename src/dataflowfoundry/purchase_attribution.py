"""What the two purchasing facts should hold, recomputed from the validated files.

The same rules as the SQL models, written a second time; `attribution` does the comparing.
"""

from collections.abc import Iterator
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from dataflowfoundry.versions import latest

LINE_KEY = ["po_id", "line_number"]


def _date(column: pa.ChunkedArray) -> pa.ChunkedArray:
    return column.cast(pa.date32(), safe=False)


def _zero(table: pa.Table, *names: str) -> pa.Table:
    for name in names:
        filled = pc.fill_null(table[name], 0).cast(pa.int64())
        table = table.set_column(table.schema.get_field_index(name), name, filled)
    return table


def _positive(values: pa.ChunkedArray) -> pa.ChunkedArray:
    return pc.max_element_wise(values, 0)


def _summed(table: pa.Table, keys: list[str], column: str, name: str) -> pa.Table:
    grouped = table.group_by(keys).aggregate([(column, "sum")])
    return grouped.select([*keys, f"{column}_sum"]).rename_columns([*keys, name])


def _promises(data: Path, deliveries: list[str]) -> pa.Table:
    """For each line, what its history says: the first date promised and how often it moved."""
    columns = [*LINE_KEY, "updated_at", "expected_date", "cancelled_quantity"]
    tables = []
    for number, delivery_id in enumerate(deliveries):
        path = data / "validated" / delivery_id / "purchase_order_lines.parquet"
        if path.exists():
            table = pq.read_table(path, columns=columns)
            tables.append(table.append_column("_delivery", pa.repeat(number, table.num_rows)))
    if not tables:
        empty = latest(data, [], "purchase_order_lines", tuple(columns[3:])).select(columns)
        tables = [empty.append_column("_delivery", pa.array([], pa.int64()))]
    order = [(name, "ascending") for name in (*LINE_KEY, "updated_at", "_delivery")]
    history = pa.concat_tables(tables, promote_options="permissive").sort_by(order)
    history = history.append_column("_row", pa.array(range(history.num_rows), pa.int64()))
    # The warehouse holds one row per line and instant: the first delivered.
    once = history.group_by([*LINE_KEY, "updated_at"]).aggregate([("_row", "min")])
    history = history.take(once["_row_min"]).sort_by(order)

    rows = history.num_rows
    before = pa.array([max(row - 1, 0) for row in range(rows)], pa.int64())
    same_line = pc.and_(
        pc.equal(history["po_id"], history["po_id"].take(before)),
        pc.equal(history["line_number"], history["line_number"].take(before)),
    )
    moved = pc.and_(
        same_line, pc.not_equal(history["expected_date"], history["expected_date"].take(before))
    )
    history = history.set_column(
        history.schema.get_field_index("_row"), "_row", pa.array(range(rows), pa.int64())
    ).append_column("_moved", moved.cast(pa.int64()))

    by_line = history.group_by(LINE_KEY).aggregate([("_row", "min"), ("_moved", "sum")])
    first = history["expected_date"].take(by_line["_row_min"])
    promises = pa.table(
        {
            "po_id": by_line["po_id"],
            "line_number": by_line["line_number"],
            "original_expected_date": first,
            "expected_revisions": by_line["_moved_sum"],
        }
    )
    then = history.join(
        promises.select([*LINE_KEY, "original_expected_date"]), keys=LINE_KEY
    ).filter(pc.less_equal(_date(pc.field("updated_at")), pc.field("original_expected_date")))
    newest = then.group_by(LINE_KEY).aggregate([("_row", "max")])
    cancelled = pa.table(
        {
            "po_id": newest["po_id"],
            "line_number": newest["line_number"],
            "cancelled_by_original_date": history["cancelled_quantity"].take(newest["_row_max"]),
        }
    )
    return _zero(promises.join(cancelled, keys=LINE_KEY), "cancelled_by_original_date")


def purchasing(
    data: Path, deliveries: list[str], warehouses: pa.Table
) -> Iterator[tuple[pa.Table, pa.Table]]:
    """Yields the order lines (still without a product version) and then the receipt lines.

    The caller sends back nothing; the second table is built from columns of the first.
    """

    def current(entity: str, *columns: str) -> pa.Table:
        return latest(data, deliveries, entity, columns)

    orders = current("purchase_orders", "supplier_id", "warehouse_id", "ordered_at", "status")
    lines = current(
        "purchase_order_lines", "product_id", "ordered_quantity", "cancelled_quantity",
        "expected_date",
    )  # fmt: skip
    lines = lines.drop_columns(["updated_at"]).join(
        orders.drop_columns(["updated_at"]), keys="po_id", join_type="inner"
    )
    lines = lines.join(_promises(data, deliveries), keys=LINE_KEY, join_type="inner")
    lines = lines.join(warehouses, keys="warehouse_id", join_type="inner")
    committed = _positive(pc.subtract(lines["ordered_quantity"], lines["cancelled_quantity"]))
    due = _positive(pc.subtract(lines["ordered_quantity"], lines["cancelled_by_original_date"]))
    lines = lines.append_column("committed_quantity", committed)
    lines = lines.append_column("due_quantity", due)

    headers = current(
        "inbound_shipments", "po_id", "warehouse_id", "dispatched_at", "received_at"
    ).select(["inbound_id", "po_id", "warehouse_id", "dispatched_at", "received_at"])
    headers = headers.rename_columns(
        ["inbound_id", "header_po_id", "received_warehouse_id", "dispatched_at", "received_at"]
    )
    items = current("inbound_shipment_items", "po_id", "quantity").drop_columns(["updated_at"])
    items = items.join(headers, keys="inbound_id", join_type="inner")
    items = items.append_column("dispatched_date", _date(items["dispatched_at"]))
    items = items.append_column("received_date", _date(items["received_at"]))
    items = items.drop_columns(["dispatched_at", "received_at"])
    promised = items.join(
        lines.select([*LINE_KEY, "original_expected_date"]), keys=LINE_KEY, join_type="inner"
    )
    confirmed = promised.filter(pc.is_valid(promised["received_date"]))
    waiting = promised.filter(pc.is_null(promised["received_date"]))

    # One row per line and day received, in order, with the running total for the line.
    day = confirmed.group_by([*LINE_KEY, "received_date"]).aggregate([("quantity", "sum")])
    day = day.sort_by([(name, "ascending") for name in (*LINE_KEY, "received_date")])
    total = pc.cumulative_sum(day["quantity_sum"].combine_chunks())
    day = day.append_column("_through", total)
    day = day.append_column("_before", pc.subtract(total, day["quantity_sum"]))
    start = day.group_by(LINE_KEY).aggregate(
        [("_before", "min"), ("received_date", "min"), ("received_date", "max")]
    )
    day = day.join(start, keys=LINE_KEY).join(
        lines.select([*LINE_KEY, "committed_quantity", "original_expected_date"]), keys=LINE_KEY
    )
    running = pc.subtract(day["_through"], day["_before_min"])
    reached = pc.and_(
        pc.greater_equal(running, day["committed_quantity"]),
        pc.greater(day["committed_quantity"], 0),
    )
    fulfilled = day.filter(reached).group_by(LINE_KEY).aggregate([("received_date", "min")])
    fulfilled = fulfilled.select([*LINE_KEY, "received_date_min"]).rename_columns(
        [*LINE_KEY, "fulfilled_date"]
    )
    on_first = day.filter(pc.equal(day["received_date"], day["received_date_min"]))
    on_first = on_first.select([*LINE_KEY, "quantity_sum"]).rename_columns(
        [*LINE_KEY, "first_received_quantity"]
    )
    received = start.select([*LINE_KEY, "received_date_min", "received_date_max"]).rename_columns(
        [*LINE_KEY, "first_received_date", "last_received_date"]
    )

    def by_line(table: pa.Table, name: str, mask: pa.ChunkedArray | None = None) -> pa.Table:
        return _summed(table if mask is None else table.filter(mask), LINE_KEY, "quantity", name)

    for extra in (
        by_line(confirmed, "received_quantity"),
        by_line(
            confirmed,
            "received_by_original_date",
            pc.less_equal(confirmed["received_date"], confirmed["original_expected_date"]),
        ),
        by_line(waiting, "unconfirmed_quantity"),
        by_line(
            waiting,
            "unconfirmed_by_original_date",
            pc.less_equal(waiting["dispatched_date"], waiting["original_expected_date"]),
        ),
        received,
        on_first,
        fulfilled,
    ):
        lines = lines.join(extra, keys=LINE_KEY)
    lines = _zero(
        lines, "received_quantity", "received_by_original_date", "unconfirmed_quantity",
        "unconfirmed_by_original_date", "first_received_quantity",
    )  # fmt: skip

    missing = _positive(pc.subtract(lines["committed_quantity"], lines["received_quantity"]))
    is_open = pc.equal(lines["status"], "open")
    is_closed = pc.equal(lines["status"], "closed")
    complete = pc.greater_equal(lines["received_quantity"], lines["committed_quantity"])
    nothing = pc.or_(
        pc.equal(lines["status"], "cancelled"), pc.equal(lines["committed_quantity"], 0)
    )
    state = pc.if_else(
        nothing,
        "cancelled",
        pc.if_else(complete, "complete", pc.if_else(is_open, "open", "closed_short")),
    )
    over = _positive(pc.subtract(lines["received_quantity"], lines["committed_quantity"]))
    lines = (
        lines.append_column("outstanding_quantity", pc.if_else(is_open, missing, 0))
        .append_column("short_quantity", pc.if_else(is_closed, missing, 0))
        .append_column("over_quantity", over)
        .append_column("line_state", state)
        .append_column("ordered_date", _date(lines["ordered_at"]))
    )
    yield lines, items
