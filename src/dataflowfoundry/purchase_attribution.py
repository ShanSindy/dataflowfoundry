"""What the purchasing facts and marts should hold, recomputed from the validated files.

The same rules as the SQL models, written a second time; `attribution` does the comparing.
"""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from dataflowfoundry import totals
from dataflowfoundry.contracts import BY_NAME
from dataflowfoundry.validation import column_name
from dataflowfoundry.versions import latest

LINE_KEY = ["po_id", "line_number"]
FILES = ("purchase_orders", "purchase_order_lines", "inbound_shipments", "inbound_shipment_items")
_ARROW = {
    "int": pa.int64(),
    "date": pa.date32(),
    "timestamp": pa.timestamp("s", tz="UTC"),
}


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


def _history(data: Path, deliveries: list[str], entity: str, columns: list[str]) -> pa.Table:
    """Every version of every record, with the delivery that first brought it."""
    tables = []
    for number, delivery_id in enumerate(deliveries):
        path = data / "validated" / delivery_id / f"{entity}.parquet"
        if path.exists():
            table = pq.read_table(path, columns=columns)
            day = date.fromisoformat(delivery_id[:10])
            table = table.append_column("_delivery", pa.repeat(number, table.num_rows))
            delivered = pa.repeat(pa.scalar(day, pa.date32()), table.num_rows)
            table = table.append_column("_delivery_id", pa.repeat(delivery_id, table.num_rows))
            tables.append(table.append_column("_delivered_on", delivered))
    if not tables:
        types = {column_name(f): _ARROW.get(f.type, pa.string()) for f in BY_NAME[entity].fields}
        schema = pa.schema([(name, types[name]) for name in columns])
        empty = schema.empty_table().append_column("_delivery", pa.array([], pa.int64()))
        empty = empty.append_column("_delivery_id", pa.array([], pa.string()))
        return empty.append_column("_delivered_on", pa.array([], pa.date32()))
    return pa.concat_tables(tables, promote_options="permissive")


def _positions(table: pa.Table) -> pa.Table:
    return table.append_column("_row", pa.array(range(table.num_rows), pa.int64()))


def _promises(data: Path, deliveries: list[str]) -> pa.Table:
    """For each line: the first date promised, how often it moved, and what was then owed."""
    columns = [*LINE_KEY, "updated_at", "expected_date", "ordered_quantity", "cancelled_quantity"]
    history = _history(data, deliveries, "purchase_order_lines", columns)
    order = [(name, "ascending") for name in (*LINE_KEY, "updated_at", "_delivery")]
    history = _positions(history.sort_by(order))
    # The warehouse holds one row per line and instant: the first delivered.
    once = history.group_by([*LINE_KEY, "updated_at"]).aggregate([("_row", "min")])
    history = history.drop_columns(["_row"]).take(once["_row_min"]).sort_by(order)

    rows = history.num_rows
    before = pa.array([max(row - 1, 0) for row in range(rows)], pa.int64())
    same_line = pc.and_(
        pc.equal(history["po_id"], history["po_id"].take(before)),
        pc.equal(history["line_number"], history["line_number"].take(before)),
    )
    moved = pc.and_(
        same_line, pc.not_equal(history["expected_date"], history["expected_date"].take(before))
    )
    history = _positions(history.append_column("_moved", moved.cast(pa.int64())))
    by_line = history.group_by(LINE_KEY).aggregate([("_row", "min"), ("_moved", "sum")])
    by_line = by_line.sort_by([(name, "ascending") for name in LINE_KEY])

    by_arrival = (*LINE_KEY, "_delivered_on", "_delivery_id", "updated_at")
    arrival = [(name, "ascending") for name in by_arrival]
    arrived = _positions(history.drop_columns(["_row"]).sort_by(arrival))
    first = arrived.group_by(LINE_KEY).aggregate([("_row", "min")])
    first = first.sort_by([(name, "ascending") for name in LINE_KEY])
    original = pc.min_element_wise(
        history["expected_date"].take(by_line["_row_min"]),
        arrived["expected_date"].take(first["_row_min"]),
    )
    promises = pa.table(
        {
            "po_id": by_line["po_id"],
            "line_number": by_line["line_number"],
            "original_expected_date": original,
            "expected_revisions": by_line["_moved_sum"],
            "_first_row": by_line["_row_min"],
        }
    )

    dated = history.join(promises.select([*LINE_KEY, "original_expected_date"]), keys=LINE_KEY)
    dated = dated.append_column("_changed_on", _date(dated["updated_at"]))
    by_then = dated.filter(pc.less_equal(dated["_changed_on"], dated["original_expected_date"]))
    newest = by_then.group_by(LINE_KEY).aggregate([("_row", "max")])
    promises = promises.join(newest, keys=LINE_KEY)
    # No version by the date: the line's first.
    row = pc.coalesce(promises["_row_max"], promises["_first_row"])
    owed = _positive(
        pc.subtract(history["ordered_quantity"].take(row), history["cancelled_quantity"].take(row))
    )
    return promises.drop_columns(["_first_row", "_row_max"]).append_column("_owed", owed)


def _cancelled_then(data: Path, deliveries: list[str], promises: pa.Table) -> pa.Table:
    """Whether each line's order stood cancelled on the line's first expected date."""
    columns = ["po_id", "updated_at", "status"]
    history = _history(data, deliveries, "purchase_orders", columns)
    order = [(name, "ascending") for name in ("po_id", "updated_at", "_delivery")]
    history = _positions(history.sort_by(order))
    once = history.group_by(["po_id", "updated_at"]).aggregate([("_row", "min")])
    history = _positions(history.drop_columns(["_row"]).take(once["_row_min"]).sort_by(order))

    dated = promises.select([*LINE_KEY, "original_expected_date"]).join(
        history.select(["po_id", "updated_at", "_row"]), keys="po_id", join_type="inner"
    )
    first = dated.group_by(LINE_KEY).aggregate([("_row", "min")])
    by_then = dated.filter(
        pc.less_equal(_date(dated["updated_at"]), dated["original_expected_date"])
    )
    newest = by_then.group_by(LINE_KEY).aggregate([("_row", "max")])
    found = first.join(newest, keys=LINE_KEY)
    row = pc.coalesce(found["_row_max"], found["_row_min"])
    return pa.table(
        {
            "po_id": found["po_id"],
            "line_number": found["line_number"],
            "_was_cancelled": pc.equal(history["status"].take(row), "cancelled"),
        }
    )


def data_through(data: Path, deliveries: list[str]) -> date | None:
    """The date of the latest delivery that carried a purchasing file."""
    days = [
        date.fromisoformat(delivery_id[:10])
        for delivery_id in deliveries
        if any(
            (data / "validated" / delivery_id / f"{entity}.parquet").exists() for entity in FILES
        )
    ]
    return max(days, default=None)


def performance(lines: pa.Table, as_of: date | None) -> pa.Table:
    """What `mart_supplier_performance` should hold, from the recomputed order lines."""
    day = pa.scalar(as_of or date.min, pa.date32())
    due = pc.and_(
        pc.less(lines["original_expected_date"], day), pc.greater(lines["due_quantity"], 0)
    )
    on_time = pc.greater_equal(lines["received_by_original_date"], lines["due_quantity"])
    in_time = pc.add(lines["received_by_original_date"], lines["unconfirmed_by_original_date"])
    unconfirmed = pc.and_(pc.invert(on_time), pc.greater_equal(in_time, lines["due_quantity"]))
    late = pc.invert(pc.or_(on_time, unconfirmed))
    finished = pc.or_(
        pc.equal(lines["line_state"], "complete"),
        pc.and_(
            pc.equal(lines["line_state"], "closed_short"),
            pc.equal(lines["unconfirmed_quantity"], 0),
        ),
    )
    received = pc.is_valid(lines["first_received_date"])
    partial = pc.and_(
        received, pc.less(lines["first_received_quantity"], lines["committed_quantity"])
    )
    filled = pc.min_element_wise(lines["received_quantity"], lines["committed_quantity"])

    def days_from_order(column: str) -> pa.ChunkedArray:
        end = lines[column].cast(pa.int32())
        start = lines["ordered_date"].cast(pa.int32())
        return pc.fill_null(pc.subtract(end, start), 0).cast(pa.int64())

    def count(mask: pa.ChunkedArray) -> pa.ChunkedArray:
        return mask.cast(pa.int64())

    def when(mask: pa.ChunkedArray, values: pa.ChunkedArray) -> pa.ChunkedArray:
        return pc.if_else(mask, values, 0).cast(pa.int64())

    month = pc.floor_temporal(lines["original_expected_date"], unit="month")
    measures = {
        "order_lines": pa.repeat(1, lines.num_rows),
        "ordered_quantity": lines["ordered_quantity"],
        "cancelled_quantity": lines["cancelled_quantity"],
        "received_quantity": lines["received_quantity"],
        "outstanding_quantity": lines["outstanding_quantity"],
        "short_quantity": lines["short_quantity"],
        "over_quantity": lines["over_quantity"],
        "lines_on_time": count(pc.and_(due, on_time)),
        "lines_late": count(pc.and_(due, late)),
        "lines_unconfirmed": count(pc.and_(due, unconfirmed)),
        "lines_finished": count(finished),
        "finished_committed": when(finished, lines["committed_quantity"]),
        "finished_filled": when(finished, filled),
        "lines_received": count(received),
        "lines_partial": count(pc.fill_null(partial, False)),
        "first_lead_days": days_from_order("first_received_date"),
        "lines_fulfilled": count(pc.is_valid(lines["fulfilled_date"])),
        "final_lead_days": days_from_order("fulfilled_date"),
        "lines_revised": count(pc.greater(lines["expected_revisions"], 0)),
    }
    key = ["expected_month", "supplier_id", "warehouse_id"]
    table = pa.table(
        {
            "expected_month": month.cast(pa.date32()),
            "supplier_id": lines["supplier_id"],
            "warehouse_id": lines["warehouse_id"],
            **measures,
        }
    )
    grouped = table.group_by(key).aggregate([(name, "sum") for name in measures])
    grouped = grouped.select([*key, *(f"{name}_sum" for name in measures)])
    grouped = grouped.rename_columns([*key, *measures])
    through = pa.repeat(day, grouped.num_rows)
    return grouped.append_column("data_through", through)


def _overdue(lines: pa.Table, as_of: date | None) -> pa.ChunkedArray:
    """Days past the first expected date, never below zero."""
    day = pa.scalar(as_of or date.min, pa.date32()).cast(pa.int32())
    start = lines["original_expected_date"].cast(pa.int32())
    return _positive(pc.subtract(day, start)).cast(pa.int64())


def outstanding(lines: pa.Table, as_of: date | None) -> pa.Table:
    """What `mart_outstanding_purchase_orders` should hold, from lines that carry their names."""
    waiting = lines.filter(pc.greater(lines["outstanding_quantity"], 0))
    return waiting.select(
        [*LINE_KEY, "supplier_id", "supplier_name", "warehouse_id", "warehouse_name",
         "product_name", "ordered_date", "original_expected_date", "current_expected_date",
         "expected_revisions", "outstanding_quantity", "unconfirmed_quantity"]
    ).append_column("days_overdue", _overdue(waiting, as_of))  # fmt: skip


def exceptions(lines: pa.Table, receipts: pa.Table, as_of: date | None) -> pa.Table:
    """What `mart_purchasing_exceptions` should hold, before supplier and warehouse names."""
    day = pa.scalar(as_of or date.min, pa.date32())
    found: list[pa.Table] = []

    def listed(kind: str, rows: pa.Table, mask: pa.ChunkedArray, when: str, quantity: str) -> None:
        kept = rows.filter(mask)  # a comparison with a missing date keeps nothing, as in SQL
        found.append(
            pa.table(
                {
                    "exception": pa.repeat(pa.scalar(kind), kept.num_rows),
                    "po_id": kept["po_id"],
                    "line_number": kept["line_number"],
                    "supplier_id": kept["supplier_id"],
                    "warehouse_id": kept["warehouse_id"],
                    "event_date": kept[when],
                    "quantity": kept[quantity],
                }
            )
        )

    cancelled = pc.equal(lines["line_state"], "cancelled")
    over = pc.and_(pc.greater(lines["over_quantity"], 0), pc.invert(cancelled))
    listed("over_received", lines, over, "last_received_date", "over_quantity")
    unwanted = pc.and_(cancelled, pc.greater(lines["received_quantity"], 0))
    listed("received_on_cancelled_line", lines, unwanted, "last_received_date", "received_quantity")
    short = pc.greater(lines["short_quantity"], 0)
    listed("closed_short", lines, short, "original_expected_date", "short_quantity")
    overdue = pc.and_(
        pc.greater(lines["outstanding_quantity"], 0), pc.greater(_overdue(lines, as_of), 0)
    )
    listed("overdue_open", lines, overdue, "original_expected_date", "outstanding_quantity")

    unconfirmed = pc.and_(
        pc.is_null(receipts["received_date"]), pc.less(receipts["original_expected_date"], day)
    )
    listed("receipt_unconfirmed", receipts, unconfirmed, "dispatched_date", "quantity")
    early = pc.less(receipts["received_date"], receipts["ordered_date"])
    listed("received_before_ordered", receipts, early, "received_date", "quantity")
    elsewhere = pc.and_(
        pc.is_valid(receipts["received_date"]),
        pc.not_equal(receipts["warehouse_id"], receipts["ordered_warehouse_id"]),
    )
    listed("received_at_another_warehouse", receipts, elsewhere, "received_date", "quantity")
    misnamed = receipts["header_names_other_order"]
    listed("shipment_names_another_order", receipts, misnamed, "dispatched_date", "quantity")
    return pa.concat_tables(found)


def purchasing(
    data: Path, deliveries: list[str], warehouses: pa.Table, found: dict[str, int]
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
    ordered_lines = lines.select(["ordered_quantity"])
    lines = lines.drop_columns(["updated_at"]).join(
        orders.drop_columns(["updated_at"]), keys="po_id", join_type="inner"
    )
    promises = _promises(data, deliveries)
    lines = lines.join(promises, keys=LINE_KEY, join_type="inner")
    lines = lines.join(warehouses, keys="warehouse_id", join_type="inner")
    then = _cancelled_then(data, deliveries, promises)
    lines = lines.join(then, keys=LINE_KEY, join_type="inner")
    committed = _positive(pc.subtract(lines["ordered_quantity"], lines["cancelled_quantity"]))
    due = pc.if_else(lines["_was_cancelled"], 0, lines["_owed"])
    lines = lines.append_column("committed_quantity", committed)
    lines = lines.append_column("due_quantity", due)

    headers = current(
        "inbound_shipments", "po_id", "warehouse_id", "dispatched_at", "received_at"
    ).select(["inbound_id", "po_id", "warehouse_id", "dispatched_at", "received_at"])
    headers = headers.rename_columns(
        ["inbound_id", "header_po_id", "received_warehouse_id", "dispatched_at", "received_at"]
    )
    items = current("inbound_shipment_items", "po_id", "quantity").drop_columns(["updated_at"])
    found.update(totals.purchases(ordered_lines, headers, items))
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
    known = pc.add(lines["received_quantity"], lines["unconfirmed_quantity"])
    covered = pc.greater_equal(known, lines["committed_quantity"])
    closed_state = pc.if_else(covered, "closed_unconfirmed", "closed_short")
    state = pc.if_else(
        nothing,
        "cancelled",
        pc.if_else(complete, "complete", pc.if_else(is_open, "open", closed_state)),
    )
    short = _positive(pc.subtract(lines["committed_quantity"], known))
    over = _positive(pc.subtract(lines["received_quantity"], lines["committed_quantity"]))
    lines = (
        lines.append_column("outstanding_quantity", pc.if_else(is_open, missing, 0))
        .append_column("short_quantity", pc.if_else(is_closed, short, 0))
        .append_column("over_quantity", over)
        .append_column("line_state", state)
        .append_column("ordered_date", _date(lines["ordered_at"]))
    )
    yield lines, items
