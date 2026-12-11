import json
from pathlib import Path

from dataflowfoundry.cli import main
from dataflowfoundry.data_dictionary import render
from dataflowfoundry.money import parse_cents

ROOT = Path(__file__).resolve().parents[2]


def test_generate_command_writes_deliveries_and_prints_a_summary(tmp_path, capsys):
    assert main(["generate", "--out", str(tmp_path / "inbox"), "--profile", "fixture"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["deliveries"] == 14
    assert (tmp_path / "inbox" / "2026-01-14" / "manifest.json").is_file()


def test_generate_command_reports_a_used_folder_without_a_traceback(tmp_path, capsys):
    (tmp_path / "keep.txt").write_text("x")
    assert main(["generate", "--out", str(tmp_path), "--profile", "fixture"]) == 2
    assert "not empty" in capsys.readouterr().err


def test_ingest_without_secrets_explains_itself(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DFF_SECRETS_DIR", str(tmp_path))
    assert main(["ingest", "--inbox", str(tmp_path), "--data", str(tmp_path)]) == 2
    assert "db_ingest_password" in capsys.readouterr().err


def test_committed_data_dictionary_matches_the_contracts():
    assert (ROOT / "docs" / "data-dictionary.md").read_text(encoding="utf-8") == render()


def test_parse_cents_is_exact_and_strict():
    assert parse_cents("0.07") == 7
    assert parse_cents("19.90") == 1990
    for bad in ("1", "1.5", "-1.00", "1,000.00", "1e3", " 1.00", "NaN", ""):
        try:
            parse_cents(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")
