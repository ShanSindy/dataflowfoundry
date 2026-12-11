"""A clean deployment has no marts until something builds them; BI setup needs them first."""

import sys
from pathlib import Path

import pytest

from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.generator import PROFILES, generate
from dataflowfoundry.load import process_inbox
from dataflowfoundry.transform import init_warehouse, transform

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bi"))
from dashboards import DASHBOARDS, chart_sql

pytestmark = pytest.mark.integration


def drop_warehouse():
    with connect(db_settings("transform")) as conn:
        relations = conn.execute(
            "SELECT schemaname, tablename, 'TABLE' FROM pg_tables "
            "WHERE schemaname IN ('marts', 'warehouse') UNION ALL "
            "SELECT schemaname, viewname, 'VIEW' FROM pg_views "
            "WHERE schemaname IN ('marts', 'warehouse')"
        ).fetchall()
        for schema, name, kind in relations:
            conn.execute(f"DROP {kind} IF EXISTS {schema}.{name} CASCADE".encode())


def line_totals():
    with connect(db_settings("bi")) as conn:
        return conn.execute("SELECT count(*), sum(net_cents) FROM marts.fct_order_line").fetchone()


def test_clean_start_gives_bi_empty_marts_then_loads_normally(clean_db, tmp_path):
    drop_warehouse()

    created = init_warehouse()["created"]

    assert "fct_order_line" in created
    with connect(db_settings("bi")) as conn:
        for dashboard in DASHBOARDS:
            for chart in dashboard["charts"]:
                conn.execute(chart_sql(chart).encode()).fetchall()
    assert line_totals() == (0, None)

    generate(tmp_path / "inbox", PROFILES["fixture"], seed=9)
    process_inbox(db_settings("ingest"), tmp_path / "inbox", tmp_path / "data")
    transform()
    incremental = line_totals()
    assert incremental[0] > 0

    assert init_warehouse() == {"created": []}
    assert line_totals() == incremental, "initialising again must not empty a loaded warehouse"

    transform(full_refresh=True)
    assert line_totals() == incremental


def test_operational_history_is_visible_without_rebuilding_the_warehouse(clean_db):
    """A failed load stops the pipeline before the build; the operator must still see it."""
    drop_warehouse()  # other tests leave incremental facts that no longer match staging
    init_warehouse()
    transform()
    with connect(db_settings("ingest")) as conn:
        conn.execute(
            "INSERT INTO ops.run (delivery_id, started_at, finished_at, outcome, failure_class) "
            "VALUES ('2026-01-01', now(), now(), 'failed', 'checksum_mismatch')"
        )
        conn.execute(
            "INSERT INTO ops.step (step, started_at, outcome) VALUES ('reconcile', now(), 'ok')"
        )

    with connect(db_settings("bi")) as conn:
        runs = conn.execute("SELECT outcome, failure_class FROM marts.mart_data_runs").fetchall()
        steps = conn.execute("SELECT step, outcome FROM marts.mart_data_steps").fetchall()

    assert runs == [("failed", "checksum_mismatch")]
    assert ("reconcile", "ok") in steps
