import json

import pytest

from dataflowfoundry.cli import main
from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect

pytestmark = pytest.mark.integration


def test_commands_migrate_ingest_and_report_failure_by_exit_code(clean_db, tmp_path, capsys):
    inbox, data = tmp_path / "inbox", tmp_path / "data"
    assert main(["migrate"]) == 0
    assert main(["generate", "--out", str(inbox), "--profile", "fixture", "--defects"]) == 0
    capsys.readouterr()
    assert main(["ingest", "--inbox", str(inbox), "--data", str(data)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert (summary["loaded"], summary["failed"]) == (14, [])
    assert summary["source_rows"] == summary["accepted_rows"] + summary["rejected_rows"]
    assert summary["rejected_rows"] > 0
    (inbox / "2026-01-02" / "orders.csv").write_bytes(b"")
    assert main(["ingest", "--inbox", str(inbox), "--data", str(data),
                 "--delivery", "2026-01-02"]) == 1  # fmt: skip


def test_ingest_through_a_date_supports_backfilling_in_steps(clean_db, tmp_path, capsys):
    inbox, data = tmp_path / "inbox", tmp_path / "data"
    assert main(["generate", "--out", str(inbox), "--profile", "fixture"]) == 0
    for through, loaded, already in (("2026-01-04", 4, 0), ("2026-01-06", 2, 4)):
        capsys.readouterr()
        assert main(["ingest", "--inbox", str(inbox), "--data", str(data),
                     "--through", through]) == 0  # fmt: skip
        summary = json.loads(capsys.readouterr().out)
        assert (summary["loaded"], summary["already_loaded"]) == (loaded, already)


def test_builds_and_reconciliations_leave_history(clean_db, tmp_path, capsys):
    inbox, data = tmp_path / "inbox", tmp_path / "data"
    assert main(["generate", "--out", str(inbox), "--profile", "fixture"]) == 0
    assert main(["ingest", "--inbox", str(inbox), "--data", str(data)]) == 0
    assert main(["transform", "--data", str(data), "--full-refresh"]) == 0
    assert main(["reconcile", "--data", str(data)]) == 0
    (next((data / "validated").glob("*/orders.parquet"))).unlink()
    assert main(["reconcile", "--data", str(data)]) == 1
    with connect(db_settings("transform")) as conn:
        history = conn.execute("SELECT step, outcome FROM ops.step ORDER BY step_id").fetchall()
    assert history == [("transform", "ok"), ("reconcile", "ok"), ("reconcile", "failed")]
