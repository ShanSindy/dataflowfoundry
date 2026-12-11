import json
import sys
from pathlib import Path

import psycopg
import pytest

import dataflowfoundry.cli as cli
from dataflowfoundry.generator import PROFILES, generate

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "orchestration" / "dags"))
from dff_steps import classify


@pytest.mark.parametrize(
    ("code", "verdict"), [(0, "ok"), (75, "retry"), (1, "fail"), (2, "fail"), (-9, "retry")]
)
def test_only_transient_failures_are_retried(code, verdict):
    assert classify(code) == verdict


def test_check_source_reports_every_bad_delivery_without_a_database(tmp_path, capsys):
    generate(tmp_path, PROFILES["fixture"], seed=1)
    assert cli.main(["check-source", "--inbox", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"deliveries": 14, "failed": []}
    (tmp_path / "2026-01-03" / "orders.csv").write_bytes(b"x")
    (tmp_path / "2026-01-05" / "manifest.json").unlink()
    assert cli.main(["check-source", "--inbox", str(tmp_path)]) == 1
    failed = json.loads(capsys.readouterr().out)["failed"]
    assert [(f["delivery_id"], f["failure_class"]) for f in failed] == [
        ("2026-01-03", "integrity_error"),
        ("2026-01-05", "manifest_error"),
    ]


def test_an_unreachable_database_exits_as_temporary(tmp_path, capsys, monkeypatch):
    def unreachable(*args, **kwargs):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(cli, "db_settings", lambda role: None)
    monkeypatch.setattr(cli, "process_inbox", unreachable)
    assert cli.main(["ingest", "--inbox", str(tmp_path), "--data", str(tmp_path)]) == 75
    assert "temporary" in capsys.readouterr().err


@pytest.mark.parametrize(("failure_class", "code"), [("database_error", 75), ("conflict", 1)])
def test_exit_code_of_a_failed_load_says_whether_to_retry(
    tmp_path, monkeypatch, failure_class, code
):
    result = {"delivery_id": "2026-01-01", "outcome": "failed", "failure_class": failure_class}
    monkeypatch.setattr(cli, "db_settings", lambda role: None)
    monkeypatch.setattr(cli, "process_inbox", lambda *a, **k: [result])
    assert cli.main(["ingest", "--inbox", str(tmp_path), "--data", str(tmp_path)]) == code
