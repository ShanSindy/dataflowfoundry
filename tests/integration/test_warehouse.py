from decimal import Decimal

import pytest

from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.generator import PROFILES, generate
from dataflowfoundry.load import process_delivery, process_inbox
from dataflowfoundry.reconcile import reconcile
from dataflowfoundry.transform import TransformError, transform

from .deliveries import scenario, write_delivery

pytestmark = pytest.mark.integration

FACTS = (
    "fct_order_line", "fct_order_fulfillment", "fct_shipment", "fct_return",
    "fct_inventory_movement", "fct_inventory_snapshot",
)  # fmt: skip


def rows(sql, role="transform"):
    with connect(db_settings(role)) as conn:
        return conn.execute(sql).fetchall()


def one(sql):
    return rows(sql)[0]


def content(table):
    """Everything in a model except bookkeeping, in a stable order."""
    result = rows(f"SELECT to_jsonb(t) - 'load_seq' FROM marts.{table} t")
    return sorted(str(sorted(r[0].items())) for r in result)


def load(inbox, data, *names):
    for name in names:
        result = process_delivery(db_settings("ingest"), inbox, data, name)
        assert result["outcome"] == "loaded", result


@pytest.fixture
def built_scenario(clean_db, tmp_path):
    names = scenario(tmp_path / "inbox")
    load(tmp_path / "inbox", tmp_path / "data", *names)
    transform(full_refresh=True)
    return tmp_path


def test_hand_calculated_sales(built_scenario):
    # O1: gross 30.00 + 10.00, discount 3.00. O2: 12.00. O3 is cancelled and excluded.
    assert one(
        "SELECT sum(gross_cents), sum(discount_cents), sum(net_sales_cents), sum(units),"
        " sum(refund_cents), sum(net_revenue_cents) FROM marts.mart_daily_sales"
    ) == (5200, 300, 4900, 6, 900, 4000)
    assert one(
        "SELECT sum(orders), round(sum(net_sales_cents)::numeric / sum(orders), 2)"
        " FROM marts.mart_daily_orders"
    ) == (2, Decimal("2450.00"))
    assert rows(
        "SELECT sales_date::text, net_sales_cents, refund_cents FROM marts.mart_daily_sales"
        " ORDER BY 1"
    ) == [("2026-01-01", 3700, 0), ("2026-01-02", 1200, 0), ("2026-01-05", 0, 900)]


def test_cost_comes_from_the_product_version_in_force_when_ordered(built_scenario):
    assert rows(
        "SELECT product_id, unit_cost_cents, is_current FROM marts.dim_product"
        " WHERE product_id = 'P1' ORDER BY valid_from"
    ) == [("P1", 400, False), ("P1", 600, True)]
    assert rows(
        "SELECT order_id, unit_cost_cents FROM marts.fct_order_line"
        " WHERE product_id = 'P1' ORDER BY 1"
    ) == [("O1", 400), ("O2", 600)]


def test_hand_calculated_fulfilment_shipping_and_returns(built_scenario):
    # O1 completes on its promised date after 46 hours. O2 is overdue and unshipped.
    assert one(
        "SELECT sum(orders_due), sum(orders_due_on_time), sum(orders_completed),"
        " sum(fulfillment_hours_total) FROM marts.mart_fulfillment_daily"
    ) == (2, 1, 1, Decimal("46.00"))
    assert one(
        "SELECT sum(shipments_delivered), sum(shipments_late), sum(shipments)"
        " FROM marts.mart_shipping_daily"
    ) == (2, 1, 2)
    assert one(
        "SELECT sum(returned_units), sum(shipped_units) FROM marts.mart_product_monthly"
    ) == (1, 5)


def test_hand_calculated_inventory(built_scenario):
    # 10 place-days with one stockout. Value at cost: 42, 42, 48, 48, 54. COGS 16.00.
    assert one(
        "SELECT sum(products), sum(products_out_of_stock), sum(inventory_value_cents),"
        " sum(cogs_cents) FROM marts.mart_inventory_daily"
    ) == (10, 1, 23400, 1600)


def test_bi_role_reads_marts_and_nothing_else(built_scenario):
    assert rows("SELECT count(*) FROM marts.fct_order_line", role="bi") == [(4,)]
    for sql in ("SELECT * FROM warehouse.stg_orders", "SELECT * FROM staging.orders"):
        with pytest.raises(Exception, match="permission denied"):
            rows(sql, role="bi")


def test_reconciliation_from_parquet_agrees_and_detects_a_difference(built_scenario):
    report = reconcile(built_scenario / "data")
    assert report["failed"] == []
    assert report["checks"]["net_sales_cents"] == {"source": 4900, "warehouse": 4900}
    assert len(report["checks"]) >= 8
    with connect(db_settings("transform")) as conn:
        conn.execute(
            "UPDATE marts.fct_order_line SET net_cents = net_cents + 1 WHERE order_id='O2'"
        )
    assert "net_sales_cents" in reconcile(built_scenario / "data")["failed"]


def test_incremental_builds_equal_a_full_refresh(clean_db, tmp_path):
    inbox, data = tmp_path / "inbox", tmp_path / "data"
    generate(inbox, PROFILES["fixture"], seed=21, defects=True)
    names = sorted(p.name for p in inbox.iterdir() if not p.name.startswith("_"))
    load(inbox, data, *names[:6])
    transform(full_refresh=True)
    load(inbox, data, *names[6:10])
    transform()
    load(inbox, data, *names[10:])
    transform()
    transform()  # nothing new: must change nothing
    incremental = {table: content(table) for table in FACTS}
    transform(full_refresh=True)
    for table in FACTS:
        assert incremental[table] == content(table), table
    assert reconcile(data)["failed"] == []


def test_a_late_price_correction_restates_cost_incrementally(built_scenario):
    inbox, data = built_scenario / "inbox", built_scenario / "data"
    write_delivery(inbox, "2026-01-05-fix1", {"products": [
        ["P1", "SKU1", "Product 1", "C1", "S1", "10.00", "4.50", "USD", "2026-01-01T05:00:00Z"]
    ]})  # fmt: skip
    load(inbox, data, "2026-01-05-fix1")
    transform()
    assert rows(
        "SELECT order_id, unit_cost_cents FROM marts.fct_order_line"
        " WHERE product_id = 'P1' ORDER BY 1"
    ) == [("O1", 450), ("O2", 600)]


def test_failed_data_test_makes_the_transform_fail(built_scenario):
    with connect(db_settings("ingest")) as conn:
        conn.execute("DELETE FROM staging.inventory_snapshots WHERE product_id = 'P1'"
                     " AND snapshot_date = '2026-01-03'")  # fmt: skip
    with pytest.raises(TransformError, match="snapshot"):
        transform(full_refresh=True)


def test_full_inbox_with_defects_builds_and_reconciles(clean_db, tmp_path):
    generate(tmp_path / "inbox", PROFILES["fixture"], seed=4, defects=True)
    process_inbox(db_settings("ingest"), tmp_path / "inbox", tmp_path / "data")
    transform(full_refresh=True)
    assert reconcile(tmp_path / "data")["failed"] == []
    assert one("SELECT count(*) > 0, sum(rejected_rows) > 0 FROM marts.mart_data_deliveries") == (
        True,
        True,
    )


def test_incremental_build_keeps_the_newest_version_when_an_older_one_arrives_late(built_scenario):
    inbox, data = built_scenario / "inbox", built_scenario / "data"

    def order(number, ordered, promised, status, changed):
        return [f"O{number}", "CU1", "W1", ordered, promised, status, "USD", changed]

    write_delivery(inbox, "2026-01-05-late", {"orders": [
        # older than the version already loaded: stored, but must not take effect
        order(1, "2026-01-01T10:00:00Z", "2026-01-03", "cancelled", "2026-01-01T11:00:00Z"),
        # newer: must take effect
        order(2, "2026-01-02T09:00:00Z", "2026-01-04", "cancelled", "2026-01-05T09:00:00Z"),
    ]})  # fmt: skip
    load(inbox, data, "2026-01-05-late")
    transform()

    assert rows(
        "SELECT DISTINCT order_id, is_cancelled FROM marts.fct_order_line"
        " WHERE order_id IN ('O1', 'O2') ORDER BY 1"
    ) == [("O1", False), ("O2", True)]
    incremental = {table: content(table) for table in FACTS}
    transform(full_refresh=True)
    for table in FACTS:
        assert incremental[table] == content(table), table
    assert reconcile(data)["failed"] == []


def assert_incremental_equals_full_refresh():
    incremental = {table: content(table) for table in FACTS}
    transform(full_refresh=True)
    for table in FACTS:
        assert incremental[table] == content(table), table


def test_reconciliation_notices_a_refund_left_on_the_wrong_order_line(built_scenario):
    with connect(db_settings("transform")) as conn:
        conn.execute("UPDATE marts.fct_order_line SET refund_cents = 900 WHERE order_id = 'O2'")
    assert reconcile(built_scenario / "data")["failed"] == [
        "line_refund_cents",
        "order_line_attribution",
    ]


def test_moving_a_warehouse_to_another_region_restates_its_facts(built_scenario):
    write_delivery(built_scenario / "inbox", "2026-01-06", {
        "regions": [["R2", "South", "2026-01-06T00:00:00Z"]],
        "warehouses": [["W1", "Warehouse 1", "R2", "2020-01-01", "2026-01-06T01:00:00Z"]],
    })  # fmt: skip
    load(built_scenario / "inbox", built_scenario / "data", "2026-01-06")
    transform()

    assert rows("SELECT DISTINCT region_id, region_name FROM marts.mart_daily_orders") == [
        ("R2", "South")
    ]
    assert reconcile(built_scenario / "data")["failed"] == []
    assert_incremental_equals_full_refresh()


def test_a_return_moved_to_another_order_leaves_nothing_on_the_old_one(built_scenario):
    # RT1 was recorded against O1; it belongs to O2, whose shipment also arrives late.
    write_delivery(built_scenario / "inbox", "2026-01-06", {
        "shipments": [["SH3", "O2", "W1", "northline", "2026-01-03T09:00:00Z", "2026-01-06",
                       "2026-01-04T09:00:00Z", "2026-01-06T09:00:00Z"]],
        "shipment_items": [["SH3", "O2", 1, 1, "2026-01-06T09:00:00Z"]],
        "returns": [["RT1", "O2", 1, 1, "9.00", "wrong_item", "2026-01-05T12:00:00Z",
                     "2026-01-06T09:00:00Z"]],
    })  # fmt: skip
    load(built_scenario / "inbox", built_scenario / "data", "2026-01-06")
    transform()

    assert rows(
        "SELECT order_id, line_number, returned_quantity, refund_cents FROM marts.fct_order_line"
        " WHERE order_id IN ('O1', 'O2') ORDER BY 1, 2"
    ) == [("O1", 1, 0, 0), ("O1", 2, 0, 0), ("O2", 1, 1, 900)]
    assert reconcile(built_scenario / "data")["failed"] == []
    assert_incremental_equals_full_refresh()


def test_a_shipment_moved_to_another_order_leaves_the_old_order(built_scenario):
    # SH2 (one unit, line 2) was booked to O1 by mistake: it carried line 2 of O2.
    write_delivery(built_scenario / "inbox", "2026-01-06", {
        "order_items": [["O2", 2, "P2", 1, "5.00", "0.00", "2026-01-06T09:00:00Z"]],
        "shipments": [["SH2", "O2", "W1", "northline", "2026-01-03T08:00:00Z", "2026-01-04",
                       "2026-01-05T10:00:00Z", "2026-01-06T09:00:00Z"]],
        "shipment_items": [["SH2", "O2", 2, 1, "2026-01-06T09:00:00Z"]],
    })  # fmt: skip
    load(built_scenario / "inbox", built_scenario / "data", "2026-01-06")
    transform()

    assert rows("SELECT order_id, shipped_units FROM marts.fct_order_fulfillment ORDER BY 1") == [
        ("O1", 4),
        ("O2", 1),
        ("O3", 0),
    ]
    assert reconcile(built_scenario / "data")["failed"] == []
    assert_incremental_equals_full_refresh()


def test_an_item_change_reaches_a_shipment_whose_header_is_on_another_order(built_scenario):
    inbox, data = built_scenario / "inbox", built_scenario / "data"
    # SH1's header moves to O2 while its items still name O1. Then one of those items changes.
    write_delivery(inbox, "2026-01-06", {"shipments": [
        ["SH1", "O2", "W1", "northline", "2026-01-02T12:00:00Z", "2026-01-04",
         "2026-01-03T15:00:00Z", "2026-01-06T09:00:00Z"]
    ]})  # fmt: skip
    load(inbox, data, "2026-01-06")
    transform()
    write_delivery(inbox, "2026-01-07", {"shipment_items": [
        ["SH1", "O1", 1, 2, "2026-01-07T09:00:00Z"]
    ]})  # fmt: skip
    load(inbox, data, "2026-01-07")
    transform()

    assert rows("SELECT units FROM marts.fct_shipment WHERE shipment_id = 'SH1'") == [(3,)]
    assert reconcile(data)["failed"] == []
    assert_incremental_equals_full_refresh()


def test_a_corrected_order_line_sent_alone_restates_its_order(built_scenario):
    """Neither the order header nor anything else about the order comes with it."""
    write_delivery(built_scenario / "inbox", "2026-01-06", {
        "order_items": [["O2", 1, "P1", 3, "12.00", "0.00", "2026-01-06T09:00:00Z"]]
    })  # fmt: skip
    load(built_scenario / "inbox", built_scenario / "data", "2026-01-06")
    transform()

    assert rows("SELECT quantity FROM marts.fct_order_line WHERE order_id = 'O2'") == [(3,)]
    units = "SELECT ordered_units FROM marts.fct_order_fulfillment WHERE order_id = 'O2'"
    assert rows(units) == [(3,)]
    assert reconcile(built_scenario / "data")["failed"] == []
    assert_incremental_equals_full_refresh()


def test_copied_facts_are_not_left_for_autovacuum_to_hold_up_publication(built_scenario):
    transform()  # incremental: the facts are copies of the published ones

    assert rows(
        "SELECT relname FROM pg_class WHERE relnamespace = 'marts'::regnamespace"
        " AND 'autovacuum_vacuum_insert_threshold=-1' = ANY(reloptions) ORDER BY 1"
    ) == [(table,) for table in sorted(FACTS)]


def test_an_item_moved_to_an_order_no_header_ever_named_reaches_that_order(built_scenario):
    """SH2 has only ever been O1's. Its item is re-sent, alone, as part of O4."""
    inbox, data = built_scenario / "inbox", built_scenario / "data"
    at = "2026-01-06T09:00:00Z"
    write_delivery(inbox, "2026-01-06", {
        "orders": [["O4", "CU1", "W1", at, "2026-01-08", "placed", "USD", at]],
        "order_items": [["O4", 2, "P2", 1, "5.00", "0.00", at]],
    })  # fmt: skip
    load(inbox, data, "2026-01-06")
    transform()
    write_delivery(inbox, "2026-01-07", {
        "shipment_items": [["SH2", "O4", 2, 1, "2026-01-07T09:00:00Z"]]
    })  # fmt: skip
    load(inbox, data, "2026-01-07")
    transform()

    assert rows(
        "SELECT order_id, shipped_quantity FROM marts.fct_order_line"
        " WHERE order_id IN ('O1', 'O4') AND line_number = 2 ORDER BY 1"
    ) == [("O1", 1), ("O4", 1)]
    assert reconcile(data)["failed"] == []
    assert_incremental_equals_full_refresh()


def test_an_order_without_lines_is_not_reported_as_a_difference(built_scenario):
    at = "2026-01-06T09:00:00Z"
    write_delivery(built_scenario / "inbox", "2026-01-06", {"orders": [
        ["O4", "CU1", "W1", at, "2026-01-08", "placed", "USD", at]
    ]})  # fmt: skip
    load(built_scenario / "inbox", built_scenario / "data", "2026-01-06")
    transform()

    assert reconcile(built_scenario / "data")["failed"] == []
