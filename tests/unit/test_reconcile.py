from datetime import UTC, datetime

import pyarrow as pa
import pyarrow.parquet as pq

from dataflowfoundry.reconcile import latest


def at(day):
    return datetime(2026, 1, day, tzinfo=UTC)


def write(data, delivery_id, rows):
    folder = data / "validated" / delivery_id
    folder.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist(rows), folder / "shipments.parquet")


def row(shipment_id, updated, delivered, carrier="x"):
    return {
        "shipment_id": shipment_id,
        "updated_at": at(updated),
        "delivered_at": delivered,
        "carrier": carrier,
    }


def test_latest_keeps_one_row_per_key_by_version_then_by_delivery_order(tmp_path):
    write(tmp_path, "d1", [row("a", 2, at(1)), row("b", 1, None, "first"), row("c", 5, None)])
    write(tmp_path, "d2", [row("a", 3, None), row("b", 1, at(2), "second"), row("c", 4, at(4))])
    result = latest(tmp_path, ["d1", "d2"], "shipments", ("delivered_at", "carrier"))
    kept = {r["shipment_id"]: (r["delivered_at"], r["carrier"]) for r in result.to_pylist()}
    assert kept == {
        "a": (None, "x"),  # the newer version wins even though its value is empty
        "b": (None, "first"),  # the same version again changes nothing
        "c": (None, "x"),  # an older version arriving later is ignored
    }


def test_latest_of_an_entity_that_was_never_delivered_is_empty(tmp_path):
    assert latest(tmp_path, ["d1"], "shipments", ("carrier",)).num_rows == 0
