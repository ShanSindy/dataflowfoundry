"""Dashboards see a build only after it has passed its checks, and never a part of one."""

import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from dataflowfoundry import attribution, cli
from dataflowfoundry import transform as module
from dataflowfoundry.attribution import Stopped
from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.load import LOAD_LOCK
from dataflowfoundry.transform import TransformError, init_warehouse, transform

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


def test_figures_filed_in_the_wrong_place_are_not_published(built_scenario, monkeypatch):
    """Every total still agrees, so only the row by row comparison can hold the build back."""
    before = published()
    add_an_order(built_scenario)
    build = module._dbt

    def misfiled(settings, arguments, schema):
        results = build(settings, arguments, schema)
        with connect(settings) as conn:
            conn.execute(f"UPDATE {schema}.fct_shipment SET carrier = 'someone else'".encode())
        return results

    monkeypatch.setattr(module, "_dbt", misfiled)
    result = transform(built_scenario / "data")

    assert (result["published"], result["failed"]) == (False, ["shipment_attribution"])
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


def test_initialising_the_warehouse_never_publishes_unchecked_figures(built_scenario):
    with connect(db_settings("transform")) as conn:
        for table in PUBLISHED:
            conn.execute(f"DROP TABLE marts.{table}")

    created = init_warehouse()["created"]

    assert set(PUBLISHED) <= set(created)
    counts = {t: rows(f"SELECT count(*) FROM marts.{t}", role="bi")[0][0] for t in PUBLISHED}
    assert counts == dict.fromkeys(PUBLISHED, 0)
    assert transform(built_scenario / "data")["published"]  # and the next build fills them
    assert rows(NET_SALES, role="bi") == [(4900,)]


def test_a_long_reader_delays_publication_without_blocking_anyone_else(built_scenario):
    add_an_order(built_scenario)
    publisher_blocked = (
        "SELECT count(*) FROM pg_locks WHERE NOT granted"
        " AND relation = 'marts.mart_shipping_daily'::regclass"
    )
    outcome = []
    builder = threading.Thread(target=lambda: outcome.append(transform(built_scenario / "data")))
    with connect(db_settings("bi")) as reader:
        # The last relation to be swapped stays locked by this open transaction...
        reader.execute("SELECT count(*) FROM marts.mart_shipping_daily")
        builder.start()
        wait_for(lambda: rows(publisher_blocked)[0][0] > 0, 120)
        # ...and while the publisher waits for it, someone else asks for a table swapped early.
        with connect(db_settings("bi")) as bystander:
            bystander.execute("SET statement_timeout = '5s'")
            assert bystander.execute("SELECT count(*) > 0 FROM marts.dim_date").fetchone() == (
                True,
            )
        # The long reader can go on to read it too, with no deadlock.
        reader.execute("SET statement_timeout = '10s'")
        assert reader.execute("SELECT count(*) > 0 FROM marts.dim_date").fetchone() == (True,)
    builder.join(timeout=120)

    assert [r["published"] for r in outcome] == [True]
    assert rows(NET_SALES, role="bi") == [(6100,)]


def test_loads_wait_while_candidates_are_checked(built_scenario, monkeypatch):
    free = []

    def watched(step):
        def observed(*args):
            free.append(rows(f"SELECT pg_try_advisory_xact_lock({LOAD_LOCK})")[0][0])
            return step(*args)

        return observed

    monkeypatch.setattr(module, "prepare", watched(module.prepare))
    monkeypatch.setattr(module, "compare", watched(module.compare))
    transform(built_scenario / "data")

    assert free == [False, False]


@pytest.mark.parametrize("step", ["prepare", "compare"])
def test_a_check_that_cannot_finish_publishes_nothing(built_scenario, monkeypatch, step):
    before = published()
    add_an_order(built_scenario)

    def broken(*args):
        raise OSError("no space left")

    monkeypatch.setattr(module, step, broken)
    with pytest.raises(OSError, match="no space left"):
        transform(built_scenario / "data")

    assert published() == before


def test_a_failed_build_stops_the_recomputation_and_waits_for_it(built_scenario, monkeypatch):
    """The thread must not outlive the call that started it, or the load lock that covers it."""
    ended, recompute = [], module.prepare

    def slow(*args):
        time.sleep(3)  # the build has failed by now
        try:
            recompute(*args)
        except Stopped:
            ended.append("stopped")
            raise
        ended.append("finished")

    def broken(*args):
        raise TransformError("dbt failed")

    monkeypatch.setattr(module, "prepare", slow)
    monkeypatch.setattr(module, "_dbt", broken)
    with pytest.raises(TransformError, match="dbt failed"):
        transform(built_scenario / "data")

    assert ended == ["stopped"]
    assert left_behind() == []


def test_an_interrupt_after_the_build_stops_the_recomputation_mid_copy(built_scenario, monkeypatch):
    """Ctrl-C while waiting for it once dbt is done, with rows already flowing to the server."""
    before = published()
    add_an_order(built_scenario)
    copying, ended, recompute = threading.Event(), [], module.prepare
    copy_in = attribution._copy_in

    def held(conn, rows_to_copy, into, stopped):
        batches = []

        def stopped_after_the_first_batch():
            if batches:
                copying.set()
                wait_for(stopped, 120)
            batches.append(1)
            return stopped()

        copy_in(conn, rows_to_copy, into, stopped_after_the_first_batch)

    def watched(*args):
        try:
            return recompute(*args)
        except Stopped:
            ended.append("stopped")
            raise

    def interrupted(timeout=None):
        assert copying.wait(30)
        raise KeyboardInterrupt

    class InterruptedWait(ThreadPoolExecutor):
        def submit(self, *args):
            future = super().submit(*args)
            future.result = interrupted
            return future

    monkeypatch.setattr(attribution, "_BATCH", 1)
    monkeypatch.setattr(attribution, "_copy_in", held)
    monkeypatch.setattr(module, "prepare", watched)
    monkeypatch.setattr(module, "ThreadPoolExecutor", InterruptedWait)
    with pytest.raises(KeyboardInterrupt):
        transform(built_scenario / "data")

    assert ended == ["stopped"]
    assert left_behind() == []
    assert published() == before


def left_behind():
    """Sessions of the transform role, advisory locks and worker threads that should be gone."""
    with connect(db_settings("migrator")) as conn:
        user = db_settings("transform").user
        found = lambda: conn.execute(  # noqa: E731
            "SELECT (SELECT count(*) FROM pg_stat_activity WHERE usename = %s),"
            " (SELECT count(*) FROM pg_locks WHERE locktype = 'advisory')",
            (user,),
        ).fetchone()
        wait_for(lambda: found() == (0, 0), 30)  # the server ends a session just after the client
    return [t.name for t in threading.enumerate() if t.name.startswith("ThreadPoolExecutor")]


@pytest.mark.parametrize("failing", ["_prepare_candidates", "_dbt", "compare", "_publish"])
def test_a_failure_at_any_stage_leaves_nothing_running_or_changed(
    built_scenario, monkeypatch, failing
):
    before = published()
    add_an_order(built_scenario)

    def broken(*args, **options):
        raise TransformError(f"{failing} failed")

    monkeypatch.setattr(module, failing, broken)
    with pytest.raises(TransformError, match=failing):
        transform(built_scenario / "data")

    assert left_behind() == []
    assert published() == before


def test_a_failed_build_cancels_a_statement_the_recomputation_is_waiting_on(
    built_scenario, monkeypatch
):
    before = published()
    add_an_order(built_scenario)
    sleeping = "SELECT count(*) FROM pg_stat_activity WHERE query LIKE 'SELECT pg_sleep%'"

    def stuck(conn, data, stopped):
        conn.execute("SELECT pg_sleep(600)")

    def broken(*args):  # only the same role may read another session's statement
        with connect(db_settings("transform"), autocommit=True) as conn:
            wait_for(lambda: conn.execute(sleeping).fetchone() == (1,), 30)
        raise TransformError("dbt failed")

    monkeypatch.setattr(module, "prepare", stuck)
    monkeypatch.setattr(module, "_dbt", broken)
    started = time.monotonic()
    with pytest.raises(TransformError, match="dbt failed"):
        transform(built_scenario / "data")

    assert time.monotonic() - started < 60
    assert left_behind() == []
    assert published() == before


def test_a_standalone_check_waits_for_a_load_or_build_to_finish(built_scenario):
    outcome = []
    check = threading.Thread(
        target=lambda: outcome.append(module.check_published(built_scenario / "data"))
    )
    waiting = "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = 'advisory'"
    with connect(db_settings("ingest")) as loader:
        loader.execute("SELECT pg_advisory_xact_lock(%s)", (LOAD_LOCK,))
        check.start()
        wait_for(lambda: rows(waiting)[0][0] > 0, 30)
        assert outcome == []
    check.join(timeout=120)

    assert [result["failed"] for result in outcome] == [[]]


def test_a_held_back_build_is_reported_as_a_failed_step(built_scenario):
    add_an_order(built_scenario)
    (built_scenario / "data" / "validated" / "2026-01-02" / "order_items.parquet").unlink()

    assert cli.main(["transform", "--data", str(built_scenario / "data")]) == 1

    last = "SELECT outcome FROM ops.step ORDER BY step_id DESC LIMIT 1"
    assert rows(last, role="ingest") == [("failed",)]


def dbt_processes():
    found = []
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            command = (entry / "cmdline").read_bytes().split(b"\0")
            state = (entry / "stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            continue
        if state != "Z" and any(part.endswith(b"/dbt") for part in command[:3]):
            found.append(int(entry.name))
    return found


def wait_for(condition, seconds):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def test_dbt_does_not_outlive_a_killed_pipeline_process(built_scenario):
    data = str(built_scenario / "data")
    parent = subprocess.Popen(  # noqa: S603 - fixed command
        [sys.executable, "-m", "dataflowfoundry", "transform", "--data", data],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for(dbt_processes, 60)
        os.kill(parent.pid, signal.SIGKILL)
        parent.wait(timeout=30)
        wait_for(lambda: not dbt_processes(), 5)
    finally:
        parent.kill()
        for pid in dbt_processes():
            os.kill(pid, signal.SIGKILL)


def test_maintenance_on_a_table_is_waited_out_without_blocking_readers(built_scenario):
    """Autovacuum takes this lock mode, and gives way only to a session that keeps waiting."""
    add_an_order(built_scenario)
    waiting = (
        "SELECT count(*) FROM pg_locks WHERE NOT granted AND mode = 'ShareUpdateExclusiveLock'"
        " AND relation = 'marts.fct_shipment'::regclass"
    )
    outcome = []
    builder = threading.Thread(target=lambda: outcome.append(transform(built_scenario / "data")))
    with connect(db_settings("transform")) as maintenance:
        maintenance.execute("LOCK TABLE marts.fct_shipment IN SHARE UPDATE EXCLUSIVE MODE")
        builder.start()
        wait_for(lambda: rows(waiting)[0][0] > 0, 120)
        assert rows("SELECT count(*) FROM marts.fct_shipment", role="bi") == [(2,)]
    builder.join(timeout=120)

    assert [r["published"] for r in outcome] == [True]
