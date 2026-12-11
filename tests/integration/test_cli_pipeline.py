import json

import pytest

from dataflowfoundry.cli import main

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
