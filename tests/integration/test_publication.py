"""Dashboards see a build only after it has passed its checks, and never a part of one."""

import threading

import psycopg
import pytest

from dataflowfoundry import transform as module
from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.transform import TransformError, transform

from .deliveries import write_delivery
from .test_warehouse import FACTS, content, load, rows
from .test_warehouse import built_scenario as built_scenario

pytestmark = pytest.mark.integration

PUBLISHED = (
    *FACTS, "dim_date", "dim_product", "dim_warehouse", "dim_customer", "mart_daily_orders",
    "mart_daily_sales", "mart_fulfillment_daily", "mart_inventory_daily", "mart_product_monthly",
    "mart_shipping_daily",
)  # fmt: skip
NET_SALES = "SELECT sum(net_cents) FROM marts.fct_order_line WHERE NOT is_cancelled"


def published():
    return {table: content(table) for table in PUBLISHED}


def add_an_order(folder):
    """One more order worth 12.00, which changes facts and marts."""
    at = "2026-01-06T09:00:00Z"
    write_delivery(folder / "inbox", "2026-01-06", {
        "orders": [["O4", "CU1", "W1", at, "2026-01-08", "placed", "USD", at]],
        "order_items": [["O4", 1, "P1", 1, "12.00", "0.00", at]],
    })  # fmt: skip
    load(folder / "inbox", folder / "data", "2026-01-06")


def test_a_failed_data_test_leaves_the_published_warehouse_as_it_was(built_scenario):
    before = published()
    add_an_order(built_scenario)
    with connect(db_settings("ingest")) as conn:
        conn.execute("DELETE FROM staging.inventory_snapshots WHERE product_id = 'P1'"
                     " AND snapshot_date = '2026-01-03'")  # fmt: skip

    with pytest.raises(TransformError, match="snapshot"):
        transform(built_scenario / "data", full_refresh=True)

    assert published() == before
    assert rows(NET_SALES, role="bi") == [(4900,)]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        rows("SELECT * FROM warehouse.fct_order_line", role="bi")


def test_totals_that_do_not_reconcile_are_not_published(built_scenario):
    before = published()
    add_an_order(built_scenario)
    (built_scenario / "data" / "validated" / "2026-01-02" / "order_items.parquet").unlink()

    result = transform(built_scenario / "data")

    assert result["published"] is False
    assert "net_sales_cents" in result["failed"]
    assert published() == before


def test_a_passing_build_is_published_and_leaves_no_candidates(built_scenario):
    add_an_order(built_scenario)

    result = transform(built_scenario / "data")

    assert (result["published"], result["failed"]) == (True, [])
    for table in PUBLISHED:
        assert rows(f"SELECT count(*) FROM marts.{table}", role="bi")[0][0] > 0, table
    assert rows(NET_SALES, role="bi") == [(6100,)]
    assert rows("SELECT tablename FROM pg_tables WHERE schemaname = 'warehouse'") == []


def test_publication_that_fails_part_way_changes_nothing(built_scenario, monkeypatch):
    before = published()
    add_an_order(built_scenario)
    names = module._published_models()
    # A last model that was never built: every earlier one has already been swapped by then.
    monkeypatch.setattr(module, "_published_models", lambda: {**names, "never_built": False})

    with pytest.raises(TransformError, match="never_built"):
        transform(built_scenario / "data")

    assert published() == before
    assert rows(NET_SALES, role="bi") == [(4900,)]


def test_incremental_builds_start_from_the_published_rows(built_scenario):
    """Seeding the candidate is what keeps an incremental build incremental."""
    cost = "SELECT unit_cost_cents FROM marts.fct_order_line WHERE order_id = 'O2'"
    with connect(db_settings("transform")) as conn:
        conn.execute("UPDATE marts.fct_order_line SET unit_cost_cents = 1 WHERE order_id = 'O2'")
    add_an_order(built_scenario)

    transform()
    assert rows(cost) == [(1,)]  # untouched order: carried over, not rebuilt

    transform(full_refresh=True)
    assert rows(cost) == [(600,)]


def test_readers_see_the_old_or_the_new_build_and_never_neither(built_scenario):
    add_an_order(built_scenario)
    seen, errors, stop = set(), [], threading.Event()

    def read():
        with connect(db_settings("bi"), autocommit=True) as conn:
            while not stop.is_set():
                try:
                    seen.add(conn.execute(NET_SALES).fetchone()[0])
                except psycopg.Error as error:
                    errors.append(error)
                    return

    reader = threading.Thread(target=read)
    reader.start()
    try:
        for _ in range(3):
            transform(built_scenario / "data")
    finally:
        stop.set()
        reader.join(timeout=30)

    assert errors == []
    assert seen <= {4900, 6100}
    assert 6100 in seen or rows(NET_SALES) == [(6100,)]
