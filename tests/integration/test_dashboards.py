"""Every dashboard figure must be a query that the read-only BI role can run on real data."""

import sys
from pathlib import Path

import pytest

from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.generator import PROFILES, generate
from dataflowfoundry.load import process_inbox
from dataflowfoundry.transform import transform

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bi"))
from dashboards import COLUMN_LABELS, DASHBOARDS, chart_sql, rows

pytestmark = pytest.mark.integration

CHARTS = [(d["slug"], c) for d in DASHBOARDS for c in d["charts"]]


@pytest.fixture(scope="module")
def warehouse(migrated, tmp_path_factory):
    root = tmp_path_factory.mktemp("bi")
    with connect(db_settings("migrator")) as conn:
        conn.execute(
            "TRUNCATE ops.delivery, ops.delivery_file, ops.rejection,"
            " ops.run, ops.step, ops.publication, ops.source_state"
        )
        tables = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'staging'"
        ).fetchall()
        conn.execute(f"TRUNCATE {', '.join('staging.' + t for (t,) in tables)}".encode())
    generate(root / "inbox", PROFILES["fixture"], seed=9, defects=True)
    process_inbox(db_settings("ingest"), root / "inbox", root / "data")
    transform(full_refresh=True)


def test_there_are_six_dashboards_with_unique_chart_names():
    assert len(DASHBOARDS) == 6
    names = [f"{slug}/{chart['name']}" for slug, chart in CHARTS]
    assert len(names) == len(set(names))


@pytest.mark.parametrize(("slug", "chart"), CHARTS, ids=[f"{s}-{c['name']}" for s, c in CHARTS])
def test_chart_query_returns_data_for_the_bi_role(warehouse, slug, chart):
    with connect(db_settings("bi")) as conn:
        rows = conn.execute(chart_sql(chart).encode()).fetchall()
    if chart["dataset"] != "mart_data_steps":  # no history until the CLI records a build
        assert rows and any(value is not None for value in rows[0])


def test_money_is_shown_in_dollars_not_cents():
    for _, chart in CHARTS:
        for item in chart["params"].get("metrics", [chart["params"].get("metric")]):
            sql = item["sqlExpression"]
            if "(USD)" in item["label"]:
                assert "/ 100.0" in sql, item["label"]


def test_every_row_of_every_dashboard_is_full():
    for dashboard in DASHBOARDS:
        widths = [[chart["width"] for chart in row] for row in rows(dashboard["charts"])]
        assert all(sum(row) == 12 for row in widths), (dashboard["slug"], widths)


def test_every_column_a_reader_sees_has_a_readable_label():
    for _, chart in CHARTS:
        for column in chart["params"].get("groupby", []):
            assert COLUMN_LABELS.get(column, column) != column, column


def test_tables_are_plain_and_every_number_has_a_format():
    for _, chart in CHARTS:
        if chart["viz"] != "table":
            continue
        params = chart["params"]
        assert params["show_cell_bars"] is False
        for item in params["metrics"]:
            assert params["column_config"][item["label"]]["d3NumberFormat"], item["label"]


def test_every_grouped_chart_is_limited_to_eight_series():
    """The test fixture is too small to show this, so the limit must be declared."""
    for _, chart in CHARTS:
        if chart["viz"] != "table" and chart["params"].get("groupby"):
            assert 1 <= chart["params"].get("limit", 0) <= 8, chart["name"]
