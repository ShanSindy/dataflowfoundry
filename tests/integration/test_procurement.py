"""Purchase orders against what arrived, worked out by hand.

Everything is ordered on 1 January and first promised for 5 January. The last delivery is dated
10 January, so every line is due. One order per business case.
"""

from datetime import date

import pytest

from dataflowfoundry import transform as module
from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.load import process_delivery
from dataflowfoundry.reconcile import reconcile
from dataflowfoundry.transform import transform

from .deliveries import write_delivery
from .test_warehouse import content, load, rows

pytestmark = pytest.mark.integration

MODELS = (
    "dim_supplier", "fct_purchase_order_line", "fct_receipt_line", "mart_supplier_performance",
    "mart_outstanding_purchase_orders", "mart_receiving_daily", "mart_purchasing_exceptions",
)  # fmt: skip


def at(day, hour=6):
    return f"2026-01-{day:02d}T{hour:02d}:00:00Z"


def order(po, status="open", day=1, supplier="S1", warehouse="W1"):
    return [po, supplier, warehouse, at(1, 1), status, at(day, 2)]


def line(po, number=1, ordered=10, cancelled=0, expected="2026-01-05", day=1, product="P1"):
    return [po, number, product, ordered, cancelled, expected, at(day, 3)]


def inbound(name, po, received, warehouse="W1", dispatched=4, day=None):
    """Header of one arrival. `received` is a day of January, or None if never confirmed."""
    stamp = at(day or received or dispatched, 8)
    arrived = at(received) if received else ""
    return [name, po, warehouse, at(dispatched, 5), arrived, stamp]


def item(name, po, quantity, number=1, day=4):
    return [name, po, number, quantity, at(day, 9)]


def build(tmp_path, name, rows_by_entity):
    write_delivery(tmp_path / "inbox", name, rows_by_entity)
    load(tmp_path / "inbox", tmp_path / "data", name)


@pytest.fixture
def purchasing(clean_db, tmp_path):
    start = at(1, 0)
    build(tmp_path, "2026-01-01", {
        "regions": [["R1", "North", start]],
        "warehouses": [["W1", "One", "R1", "2020-01-01", start],
                       ["W2", "Two", "R1", "2020-01-01", start]],
        "suppliers": [["S1", "Supplier 1", start], ["S2", "Supplier 2", start]],
        "categories": [["C1", "Tools", start]],
        "products": [["P1", "SKU1", "Hammer", "C1", "S1", "10.00", "4.00", "USD", start],
                     ["P2", "SKU2", "Saw", "C1", "S1", "20.00", "9.00", "USD", start]],
        "customers": [["CU1", "Customer 1", "R1", "consumer", start]],
        "purchase_orders": [order(f"PO{n}") for n in range(1, 10)],
        "purchase_order_lines": [line("PO1"), line("PO1", 2, product="P2")]
        + [line(f"PO{n}") for n in range(2, 10)],
    })  # fmt: skip
    build(tmp_path, "2026-01-10", {
        "purchase_orders": [
            order("PO3", "cancelled", day=7),  # cancelled after it was already late
            order("PO4", "cancelled", day=2),  # cancelled in good time
            order("PO5", "closed", day=6),
            order("PO6", "closed", day=6),
        ],
        "purchase_order_lines": [
            line("PO2", expected="2026-01-09", day=4),
            line("PO3", cancelled=10, day=7),
            line("PO4", cancelled=10, day=2),
        ],
        "inbound_shipments": [
            inbound("IN1", "PO1", 5),
            inbound("IN2", "PO1", 4, dispatched=3),
            inbound("IN3", "PO1", 8),
            inbound("IN4", "PO2", 9),
            inbound("IN5", "PO5", 5),
            inbound("IN6", "PO6", 5),
            inbound("IN7", "PO7", None),
            inbound("IN9", "PO9", 5, warehouse="W2"),
        ],
        "inbound_shipment_items": [
            item("IN1", "PO1", 10),
            item("IN2", "PO1", 6, number=2),
            item("IN3", "PO1", 4, number=2),
            item("IN4", "PO2", 10),
            item("IN5", "PO5", 8),
            item("IN6", "PO6", 12),
            item("IN7", "PO7", 10),
            item("IN9", "PO9", 10),
        ],
    })  # fmt: skip
    transform(tmp_path / "data", full_refresh=True)
    return tmp_path


def lines(*columns):
    selected = ", ".join(columns)
    table = "marts.fct_purchase_order_line"
    found = rows(f"SELECT po_id, line_number, {selected} FROM {table}")
    return {(po, number): values for po, number, *values in found}


def performance(*columns):
    selected = ", ".join(f"sum({c})::bigint" for c in columns)
    table = "marts.mart_supplier_performance"
    return rows(f"SELECT {selected} FROM {table}")[0]


def everything():
    return {model: content(model) for model in MODELS}


def test_each_line_ends_in_the_state_its_history_implies(purchasing):
    state = lines("line_state", "received_quantity", "outstanding_quantity", "short_quantity",
                  "over_quantity")  # fmt: skip

    assert state == {
        ("PO1", 1): ["complete", 10, 0, 0, 0],
        ("PO1", 2): ["complete", 10, 0, 0, 0],
        ("PO2", 1): ["complete", 10, 0, 0, 0],
        ("PO3", 1): ["cancelled", 0, 0, 0, 0],
        ("PO4", 1): ["cancelled", 0, 0, 0, 0],
        ("PO5", 1): ["closed_short", 8, 0, 2, 0],
        ("PO6", 1): ["complete", 12, 0, 0, 2],
        ("PO7", 1): ["open", 0, 10, 0, 0],
        ("PO8", 1): ["open", 0, 10, 0, 0],
        ("PO9", 1): ["complete", 10, 0, 0, 0],
    }
    assert reconcile(purchasing / "data")["failed"] == []


def test_supplier_measures_match_the_hand_count(purchasing):
    on_time, late, unconfirmed = performance("lines_on_time", "lines_late", "lines_unconfirmed")
    # On time: PO1 line 1, PO6, PO9. Late: PO1 line 2, PO2 (moved), PO3 (cancelled too late), PO5
    # (short), PO8 (nothing). PO7 left but was never confirmed. PO4 was cancelled in time.
    assert (on_time, late, unconfirmed) == (3, 5, 1)
    assert performance("lines_finished", "finished_committed", "finished_filled") == (6, 60, 58)
    assert performance("lines_received", "lines_partial", "first_lead_days") == (6, 2, 27)
    assert performance("lines_fulfilled", "final_lead_days", "lines_revised") == (5, 27, 1)
    assert performance("outstanding_quantity", "short_quantity", "over_quantity") == (20, 2, 2)


def test_moving_the_expected_date_does_not_make_a_late_line_on_time(purchasing):
    assert lines("original_expected_date", "current_expected_date", "expected_revisions")[
        ("PO2", 1)
    ] == [date(2026, 1, 5), date(2026, 1, 9), 1]

    build(purchasing, "2026-01-11", {
        "purchase_order_lines": [line("PO2", expected="2026-01-20", day=11)]
    })  # fmt: skip
    transform(purchasing / "data")

    assert lines("original_expected_date", "expected_revisions")[("PO2", 1)] == [
        date(2026, 1, 5),
        2,
    ]
    assert performance("lines_on_time", "lines_late") == (3, 5)


def test_exceptions_stay_visible(purchasing):
    found = rows("SELECT exception, po_id, quantity FROM marts.mart_purchasing_exceptions")

    assert sorted(found) == [
        ("closed_short", "PO5", 2),
        ("over_received", "PO6", 2),
        ("overdue_open", "PO7", 10),
        ("overdue_open", "PO8", 10),
        ("receipt_unconfirmed", "PO7", 10),
        ("received_at_another_warehouse", "PO9", 10),
    ]


@pytest.mark.parametrize("ordered", [3, 15])
def test_changing_the_ordered_quantity_afterwards_does_not_change_punctuality(purchasing, ordered):
    po = "PO5" if ordered == 3 else "PO1"  # PO5 was late with 8 of 10; PO1 line 1 was on time
    build(purchasing, "2026-01-11", {
        "purchase_order_lines": [line(po, ordered=ordered, day=11)]
    })  # fmt: skip
    transform(purchasing / "data")

    assert lines("due_quantity")[(po, 1)] == [10]
    assert performance("lines_on_time", "lines_late") == (3, 5)
    assert reconcile(purchasing / "data")["failed"] == []


def test_a_backdated_version_cannot_move_the_first_promise(purchasing):
    stamped_before_the_original = [
        "PO8", 1, "P1", 10, 0, "2026-01-20", "2026-01-01T01:00:00Z"
    ]  # fmt: skip
    build(purchasing, "2026-01-11", {"purchase_order_lines": [stamped_before_the_original]})
    transform(purchasing / "data")

    assert lines("original_expected_date")[("PO8", 1)] == [date(2026, 1, 5)]
    assert performance("lines_on_time", "lines_late") == (3, 5)
    assert reconcile(purchasing / "data")["failed"] == []


def test_an_unconfirmed_receipt_is_not_counted_as_short(purchasing):
    build(purchasing, "2026-01-11", {"purchase_orders": [order("PO7", "closed", day=11)]})
    transform(purchasing / "data")

    assert lines("line_state", "short_quantity")[("PO7", 1)] == ["closed_unconfirmed", 0]
    assert performance("lines_finished", "finished_committed", "short_quantity") == (6, 60, 2)
    assert reconcile(purchasing / "data")["failed"] == []


def test_a_header_cancelled_in_time_is_not_judged(purchasing):
    build(purchasing, "2026-01-11", {
        "purchase_orders": [order("PO8", "cancelled", day=2)]  # the line still says nothing
    })  # fmt: skip
    transform(purchasing / "data")

    assert lines("due_quantity", "line_state")[("PO8", 1)] == [0, "cancelled"]
    assert performance("lines_on_time", "lines_late") == (3, 4)
    assert reconcile(purchasing / "data")["failed"] == []


@pytest.mark.parametrize(
    ("history", "due", "late"),
    [
        # Cancelled, reopened before the date, cancelled again after it: the line was owed.
        ([("cancelled", 2), ("open", 3), ("cancelled", 9)], 10, 5),
        # Cancelled in time and reopened only after the date: nothing was owed then.
        ([("cancelled", 2), ("open", 8)], 0, 4),
    ],
)
def test_a_reopened_order_is_judged_by_how_it_stood_on_the_date(purchasing, history, due, late):
    build(purchasing, "2026-01-11", {
        "purchase_orders": [order("PO8", status, day=day) for status, day in history]
    })  # fmt: skip
    transform(purchasing / "data")

    assert lines("due_quantity")[("PO8", 1)] == [due]
    assert performance("lines_late") == (late,)
    assert reconcile(purchasing / "data")["failed"] == []


def test_a_fix_folder_cannot_move_the_first_promise(purchasing):
    stamped_before_the_original = [
        "PO8", 1, "P1", 10, 0, "2026-01-20", "2026-01-01T01:00:00Z"
    ]  # fmt: skip
    build(purchasing, "2026-01-01-fix1", {"purchase_order_lines": [stamped_before_the_original]})
    transform(purchasing / "data")

    assert lines("original_expected_date")[("PO8", 1)] == [date(2026, 1, 5)]
    assert performance("lines_on_time", "lines_late") == (3, 5)
    assert reconcile(purchasing / "data")["failed"] == []


def test_a_retail_delivery_does_not_make_purchasing_look_current(purchasing):
    build(purchasing, "2026-01-31", {"regions": [["R2", "South", at(31)]]})
    transform(purchasing / "data")

    assert rows("SELECT max(data_through) FROM marts.mart_supplier_performance") == [
        (date(2026, 1, 10),)
    ]
    assert rows("SELECT max(days_overdue) FROM marts.mart_outstanding_purchase_orders") == [(5,)]
    assert reconcile(purchasing / "data")["failed"] == []


def correct(tmp_path):
    """Move a delivery to another order, and correct a supplier, a warehouse and a quantity."""
    build(tmp_path, "2026-01-12", {
        "purchase_orders": [order("PO1", day=11, supplier="S2")],
        "inbound_shipments": [
            inbound("IN6", "PO8", 5, day=11),  # was recorded against PO6
            inbound("IN7", "PO7", 5, day=11),  # the confirmation arrives at last
            inbound("IN9", "PO9", 5, warehouse="W1", day=11),
        ],
        "inbound_shipment_items": [
            item("IN6", "PO8", 12, day=11),
            item("IN5", "PO5", 9, day=11),
        ],
    })  # fmt: skip
    transform(tmp_path / "data")


def test_corrections_restate_both_the_old_and_the_new_place(purchasing):
    correct(purchasing)

    state = lines("supplier_id", "received_quantity", "short_quantity", "over_quantity")
    assert state[("PO6", 1)] == ["S1", 0, 10, 0]
    assert state[("PO8", 1)] == ["S1", 12, 0, 2]
    assert state[("PO1", 1)] == ["S2", 10, 0, 0]
    assert state[("PO5", 1)] == ["S1", 9, 1, 0]
    assert state[("PO7", 1)] == ["S1", 10, 0, 0]
    assert rows(
        "SELECT supplier_id, warehouse_id FROM marts.fct_receipt_line"
        " WHERE inbound_id IN ('IN1', 'IN9') ORDER BY inbound_id"
    ) == [("S2", "W1"), ("S1", "W1")]
    assert rows("SELECT sum(units_at_another_warehouse) FROM marts.mart_receiving_daily") == [(0,)]
    assert rows(
        "SELECT order_lines FROM marts.mart_supplier_performance WHERE supplier_id = 'S2'"
    ) == [(2,)]
    assert reconcile(purchasing / "data")["failed"] == []


def test_building_after_corrections_equals_building_from_nothing(purchasing):
    correct(purchasing)
    after = everything()

    transform(purchasing / "data", full_refresh=True)

    assert everything() == after


def test_repeated_events_are_quarantined_and_change_nothing(purchasing):
    before = everything()
    write_delivery(purchasing / "inbox", "2026-01-10-r2", {
        "purchase_order_lines": [line("PO2", expected="2026-01-09", day=4), line("PO1")],
        "inbound_shipments": [inbound("IN1", "PO1", 5)],
        "inbound_shipment_items": [item("IN1", "PO1", 10), item("IN5", "PO5", 8)],
    })  # fmt: skip
    result = process_delivery(
        db_settings("ingest"), purchasing / "inbox", purchasing / "data", "2026-01-10-r2",
        max_reject_ratio=1.0,
    )  # fmt: skip

    assert (result["outcome"], result["accepted_rows"], result["rejected_rows"]) == ("loaded", 0, 5)
    assert transform(purchasing / "data")["published"]
    assert everything() == before


def test_an_older_version_arriving_late_counts_as_history_not_as_current(purchasing):
    build(purchasing, "2026-01-11", {
        "purchase_order_lines": [line("PO2", expected="2026-01-07", day=3)]
    })  # fmt: skip
    transform(purchasing / "data")

    assert lines("original_expected_date", "current_expected_date", "expected_revisions")[
        ("PO2", 1)
    ] == [date(2026, 1, 5), date(2026, 1, 9), 2]
    assert reconcile(purchasing / "data")["failed"] == []


TAMPERED = {
    "every due line shown as on time": (
        "performance_attribution",
        "UPDATE marts.mart_supplier_performance SET lines_on_time = lines_on_time + lines_late,"
        " lines_late = 0",
    ),
    "performance shown under another supplier's name": (
        "performance_attribution",
        "UPDATE marts.mart_supplier_performance SET supplier_name = 'Supplier 2'",
    ),
    "performance filed under another supplier": (
        "performance_attribution",
        "UPDATE marts.mart_supplier_performance SET supplier_id = 'S2'",
    ),
    "receipts swapped between lines": (
        "purchase_line_attribution",
        "UPDATE marts.fct_purchase_order_line SET received_quantity ="
        " CASE po_id WHEN 'PO5' THEN 12 ELSE 8 END WHERE po_id IN ('PO5', 'PO6')",
    ),
    "original date replaced by the revised one": (
        "purchase_line_attribution",
        "UPDATE marts.fct_purchase_order_line SET original_expected_date = current_expected_date",
    ),
    "line filed under another supplier": (
        "purchase_line_attribution",
        "UPDATE marts.fct_purchase_order_line SET supplier_id = 'S2' WHERE po_id = 'PO1'",
    ),
    "receipt filed under the ordered warehouse": (
        "receipt_attribution",
        "UPDATE marts.fct_receipt_line SET warehouse_id = ordered_warehouse_id",
    ),
    "unconfirmed receipt given a date": (
        "receipt_attribution",
        "UPDATE marts.fct_receipt_line SET received_date = dispatched_date"
        " WHERE received_date IS NULL",
    ),
}

OUTSTANDING = "marts.mart_outstanding_purchase_orders"
EXCEPTIONS = "marts.mart_purchasing_exceptions"
TAMPERED |= {
    case: (check, statement)
    for check, cases in {
        "outstanding_attribution": {
            "an outstanding line missing": f"DELETE FROM {OUTSTANDING} WHERE po_id = 'PO8'",
            "an outstanding line listed twice": f"INSERT INTO {OUTSTANDING}"
            f" SELECT * FROM {OUTSTANDING} WHERE po_id = 'PO8'",
            "a line listed that is not outstanding": f"INSERT INTO {OUTSTANDING} (po_id,"
            f" line_number, outstanding_quantity) VALUES ('PO5', 1, 2)",
            "outstanding units moved between lines": f"UPDATE {OUTSTANDING} SET"
            " outstanding_quantity = outstanding_quantity"
            " + CASE po_id WHEN 'PO7' THEN 1 ELSE -1 END WHERE po_id IN ('PO7', 'PO8')",
            "outstanding under another supplier": f"UPDATE {OUTSTANDING}"
            " SET supplier_id = 'S2', supplier_name = 'Supplier 2' WHERE po_id = 'PO8'",
            "outstanding at another warehouse": f"UPDATE {OUTSTANDING}"
            " SET warehouse_id = 'W2', warehouse_name = 'Two' WHERE po_id = 'PO8'",
            "outstanding of another product": f"UPDATE {OUTSTANDING} SET product_name = 'Saw'",
            "outstanding less overdue": f"UPDATE {OUTSTANDING} SET days_overdue = 0",
        },
        "exception_attribution": {
            "an exception missing": f"DELETE FROM {EXCEPTIONS} WHERE exception = 'closed_short'",
            "an exception listed twice": f"INSERT INTO {EXCEPTIONS}"
            f" SELECT * FROM {EXCEPTIONS} WHERE exception = 'closed_short'",
            "an exception relabelled": f"UPDATE {EXCEPTIONS} SET exception = 'over_received'"
            " WHERE exception = 'closed_short'",
            "exception units moved between lines": f"UPDATE {EXCEPTIONS} SET quantity ="
            " quantity + CASE exception WHEN 'closed_short' THEN 1 ELSE -1 END"
            " WHERE exception IN ('closed_short', 'over_received')",
            "exception against the ordered warehouse": f"UPDATE {EXCEPTIONS}"
            " SET warehouse_id = 'W1', warehouse_name = 'One'"
            " WHERE exception = 'received_at_another_warehouse'",
            "exception under another supplier's name": f"UPDATE {EXCEPTIONS}"
            " SET supplier_name = 'Supplier 2'",
        },
    }.items()
    for case, statement in cases.items()
}


@pytest.mark.parametrize("case", TAMPERED)
def test_reconciliation_notices_purchasing_figures_in_the_wrong_place(purchasing, case):
    check, statement = TAMPERED[case]
    with connect(db_settings("transform")) as conn:
        conn.execute(statement)

    assert check in reconcile(purchasing / "data")["failed"]


def test_a_wrong_purchasing_mart_is_not_published(purchasing, monkeypatch):
    before = everything()
    build(purchasing, "2026-01-11", {
        "inbound_shipments": [inbound("IN8", "PO8", 11, dispatched=10)],
        "inbound_shipment_items": [item("IN8", "PO8", 4, day=11)],
    })  # fmt: skip
    run_dbt = module._dbt

    def misfiled(settings, arguments, schema):
        results = run_dbt(settings, arguments, schema)
        with connect(settings) as conn:
            for table in ("mart_outstanding_purchase_orders", "mart_purchasing_exceptions"):
                conn.execute(f"UPDATE {schema}.{table} SET warehouse_name = 'Elsewhere'".encode())
        return results

    monkeypatch.setattr(module, "_dbt", misfiled)
    result = transform(purchasing / "data")

    assert result["published"] is False
    assert result["failed"] == ["outstanding_attribution", "exception_attribution"]
    assert everything() == before


def test_the_rarer_exceptions_and_the_name_in_force_when_ordered(purchasing):
    before = "2025-12-31T08:00:00Z"
    build(purchasing, "2026-01-11", {
        "products": [["P1", "SKU1", "Mallet", "C1", "S1", "10.00", "4.00", "USD", at(11, 1)]],
        "inbound_shipments": [
            inbound("IN10", "PO3", 6),  # against a cancelled line
            ["IN11", "PO8", "W1", "2025-12-30T05:00:00Z", before, at(11, 1)],  # before the order
            inbound("IN12", "PO1", 6),  # header names PO1, the item PO8
        ],
        "inbound_shipment_items": [
            item("IN10", "PO3", 3, day=11),
            item("IN11", "PO8", 2, day=11),
            item("IN12", "PO8", 1, day=11),
        ],
    })  # fmt: skip
    assert transform(purchasing / "data")["published"]

    found = rows(
        f"SELECT exception, po_id, quantity FROM {EXCEPTIONS} WHERE exception IN"
        " ('received_on_cancelled_line', 'received_before_ordered',"
        " 'shipment_names_another_order') ORDER BY 1"
    )
    assert found == [
        ("received_before_ordered", "PO8", 2),
        ("received_on_cancelled_line", "PO3", 3),
        ("shipment_names_another_order", "PO8", 1),
    ]
    assert rows(f"SELECT DISTINCT product_name FROM {OUTSTANDING}") == [("Hammer",)]
    assert reconcile(purchasing / "data")["failed"] == []


def ingest(folder, name, **options):
    settings = db_settings("ingest")
    return process_delivery(settings, folder / "inbox", folder / "data", name, **options)


def test_orders_from_before_the_upgrade_are_recovered_once_delivered(purchasing):
    """A receipt for an order the database never held is refused, then loads once it arrives."""
    write_delivery(purchasing / "inbox", "2026-01-11", {
        "inbound_shipments": [inbound("IN20", "PO20", 11, dispatched=10)],
        "inbound_shipment_items": [item("IN20", "PO20", 7, day=11)],
    })  # fmt: skip
    refused = ingest(purchasing, "2026-01-11")
    assert (refused["outcome"], refused["failure_class"]) == ("failed", "quality_threshold")

    build(purchasing, "2026-01-12", {
        "purchase_orders": [order("PO20")],
        "purchase_order_lines": [line("PO20")],
    })  # fmt: skip
    retried = ingest(purchasing, "2026-01-11")
    assert (retried["accepted_rows"], retried["rejected_rows"]) == (2, 0)
    assert transform(purchasing / "data")["published"]
    assert lines("received_quantity", "outstanding_quantity")[("PO20", 1)] == [7, 3]
    assert reconcile(purchasing / "data")["failed"] == []


def test_set_aside_records_are_reprocessed_oldest_first(purchasing):
    """The header is in one delivery and its item in the next. A ratio of 1 stands in for
    deliveries large enough that these records stay under the rejection limit."""
    for name, rows_by_entity in (
        ("2026-01-11", {"inbound_shipments": [inbound("IN20", "PO20", 11, dispatched=10)]}),
        ("2026-01-12", {"inbound_shipment_items": [item("IN20", "PO20", 7, day=11)]}),
    ):
        write_delivery(purchasing / "inbox", name, rows_by_entity)
        held = ingest(purchasing, name, max_reject_ratio=1.0)
        assert (held["accepted_rows"], held["rejected_rows"]) == (0, 1)
    assert rows("SELECT DISTINCT rule FROM ops.rejection WHERE delivery_id >= '2026-01-11'") == [
        ("unknown_reference",)
    ]
    build(purchasing, "2026-01-13", {
        "purchase_orders": [order("PO20")],
        "purchase_order_lines": [line("PO20")],
    })  # fmt: skip

    early = ingest(purchasing, "2026-01-12", reprocess=True, max_reject_ratio=1.0)
    assert early["rejected_rows"] == 1  # its header has not come back yet
    for name in ("2026-01-11", "2026-01-12"):
        assert ingest(purchasing, name, reprocess=True)["rejected_rows"] == 0
    assert transform(purchasing / "data")["published"]
    assert lines("received_quantity")[("PO20", 1)] == [7]
    assert reconcile(purchasing / "data")["failed"] == []
