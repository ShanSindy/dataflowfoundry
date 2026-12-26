"""Totals can agree while figures sit on the wrong line, warehouse or region."""

import pytest

from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.load import process_delivery
from dataflowfoundry.reconcile import reconcile
from dataflowfoundry.transform import transform

from .deliveries import write_delivery
from .test_warehouse import assert_incremental_equals_full_refresh, load, rows
from .test_warehouse import built_scenario as built_scenario

pytestmark = pytest.mark.integration

# Each statement moves something and leaves every total as it was.
MISPLACED = {
    "refund moved to another line": (
        "order_line_attribution",
        "UPDATE marts.fct_order_line SET refund_cents = CASE line_number WHEN 2 THEN 900 ELSE 0 END"
        " WHERE order_id = 'O1'",
    ),
    "shipped units swapped between lines": (
        "order_line_attribution",
        "UPDATE marts.fct_order_line SET shipped_quantity = 5 - shipped_quantity"
        " WHERE order_id = 'O1'",
    ),
    "line assigned to another product version": (
        "order_line_attribution",
        "UPDATE marts.fct_order_line SET unit_cost_cents ="
        " CASE order_id WHEN 'O1' THEN 600 ELSE 400 END WHERE product_id = 'P1'",
    ),
    "order in the wrong region": (
        "order_line_attribution",
        "UPDATE marts.fct_order_line SET region_id = 'elsewhere' WHERE order_id = 'O2'",
    ),
    "shipment at the wrong warehouse": (
        "shipment_attribution",
        "UPDATE marts.fct_shipment SET warehouse_id = 'W9' WHERE shipment_id = 'SH1'",
    ),
    "shipped units credited to the wrong order": (
        "order_attribution",
        "UPDATE marts.fct_order_fulfillment SET shipped_units ="
        " CASE order_id WHEN 'O1' THEN 0 ELSE 5 END WHERE order_id IN ('O1', 'O2')",
    ),
    "return against the wrong line": (
        "return_attribution",
        "UPDATE marts.fct_return SET line_number = 2 WHERE return_id = 'RT1'",
    ),
    "movement on the wrong product": (
        "movement_attribution",
        "UPDATE marts.fct_inventory_movement SET product_id ="
        " CASE movement_id WHEN 'M1' THEN 'P2' ELSE 'P1' END WHERE movement_id IN ('M1', 'M2')",
    ),
    "stock swapped between products": (
        "snapshot_attribution",
        "UPDATE marts.fct_inventory_snapshot SET on_hand ="
        " CASE product_id WHEN 'P1' THEN 1 ELSE 10 END WHERE snapshot_date = '2026-01-01'",
    ),
}


@pytest.mark.parametrize(("check", "statement"), MISPLACED.values(), ids=MISPLACED.keys())
def test_reconciliation_names_figures_that_sit_in_the_wrong_place(built_scenario, check, statement):
    with connect(db_settings("transform")) as conn:
        conn.execute(statement)

    report = reconcile(built_scenario / "data")

    assert check in report["failed"], report["failed"]
    assert report["checks"][check]["examples"]


def test_a_record_corrected_back_and_forth_and_replayed_stays_in_one_place(built_scenario):
    inbox, data = built_scenario / "inbox", built_scenario / "data"
    where = (
        "SELECT order_id, sum(refund_cents) FROM marts.fct_order_line"
        " WHERE order_id IN ('O1', 'O2') GROUP BY 1 ORDER BY 1"
    )
    shipped = {"SH3": ["SH3", "O2", "W1", "northline", "2026-01-03T09:00:00Z", "2026-01-06",
                       "2026-01-04T09:00:00Z", "2026-01-06T08:00:00Z"]}  # fmt: skip
    write_delivery(inbox, "2026-01-06", {
        "shipments": [shipped["SH3"]],
        "shipment_items": [["SH3", "O2", 1, 1, "2026-01-06T08:00:00Z"]],
    })  # fmt: skip
    load(inbox, data, "2026-01-06")
    for number, order in enumerate(("O2", "O1", "O2"), start=7):
        name = f"2026-01-{number:02d}"
        write_delivery(inbox, name, {"returns": [
            ["RT1", order, 1, 1, "9.00", "wrong_item", "2026-01-05T12:00:00Z",
             f"{name}T09:00:00Z"]
        ]})  # fmt: skip
        load(inbox, data, name)
        transform()
        assert reconcile(data)["failed"] == []
        expected = [("O1", 900 if order == "O1" else 0), ("O2", 900 if order == "O2" else 0)]
        assert rows(where) == expected

    transform()  # nothing new: the same answer again
    assert reconcile(data)["failed"] == []
    assert rows(where) == [("O1", 0), ("O2", 900)]
    assert_incremental_equals_full_refresh()


def test_both_implementations_price_a_change_at_the_exact_boundary_alike(built_scenario):
    def cost(at, value):
        return ["P1", "SKU1", "Product 1", "C1", "S1", "12.00", value, "USD", at]

    # In the same second as order O2, and at the midnight that ends 3 January.
    write_delivery(built_scenario / "inbox", "2026-01-06", {"products": [
        cost("2026-01-02T09:00:00Z", "7.00"),
        cost("2026-01-04T00:00:00Z", "8.00"),
    ]})  # fmt: skip
    load(built_scenario / "inbox", built_scenario / "data", "2026-01-06")
    transform()

    assert rows("SELECT unit_cost_cents FROM marts.fct_order_line WHERE order_id = 'O2'") == [
        (700,)
    ]
    assert rows(
        "SELECT snapshot_date::text, value_cents / on_hand FROM marts.fct_inventory_snapshot"
        " WHERE product_id = 'P1' AND snapshot_date IN ('2026-01-03', '2026-01-04') ORDER BY 1"
    ) == [("2026-01-03", 700), ("2026-01-04", 800)]
    assert reconcile(built_scenario / "data")["failed"] == []
    assert_incremental_equals_full_refresh()


def test_replaying_a_delivery_from_raw_changes_no_attribution(built_scenario):
    inbox, data = built_scenario / "inbox", built_scenario / "data"
    settings = db_settings("ingest")

    again = process_delivery(settings, inbox, data, "2026-01-02")
    replayed = process_delivery(settings, inbox, data, "2026-01-02", reprocess=True)
    transform()

    assert (again["outcome"], replayed["outcome"]) == ("already_loaded", "loaded")
    assert reconcile(data)["failed"] == []
    assert_incremental_equals_full_refresh()
