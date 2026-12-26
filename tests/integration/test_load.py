import errno
import hashlib
import json
import shutil
import threading
from collections import Counter
from pathlib import Path

import psycopg
import pyarrow.parquet as pq
import pytest

import dataflowfoundry.load as load
from dataflowfoundry.config import db_settings
from dataflowfoundry.contracts import ENTITIES
from dataflowfoundry.db import connect
from dataflowfoundry.generator import PROFILES, generate
from dataflowfoundry.migrate import migrate, staging_ddl

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
RULE_FOR_DEFECT = {
    "missing_required": "missing_required",
    "bad_timestamp": "bad_timestamp",
    "unknown_enum": "unknown_value",
    "bad_money": "bad_money",
    "negative_quantity": "below_minimum",
    "unknown_reference": "unknown_reference",
    "duplicate_row": "duplicate_row",
    "delivered_before_shipped": "delivered_before_shipped",
    "cancelled_exceeds_ordered": "cancelled_exceeds_ordered",
    "received_before_dispatched": "received_before_dispatched",
}


@pytest.fixture(scope="module")
def clean_inbox(tmp_path_factory):
    root = tmp_path_factory.mktemp("clean")
    generate(root, PROFILES["fixture"], seed=11)
    return root


@pytest.fixture(scope="module")
def dirty_inbox(tmp_path_factory):
    root = tmp_path_factory.mktemp("dirty")
    generate(root, PROFILES["fixture"], seed=11, defects=True)
    return root


@pytest.fixture
def inbox(clean_inbox, tmp_path):
    shutil.copytree(clean_inbox, tmp_path / "inbox")
    return tmp_path / "inbox"


def query(sql, params=()):
    with connect(db_settings("ingest")) as conn:
        return conn.execute(sql, params).fetchall()


def staging_counts():
    return {e.name: query(f"SELECT count(*) FROM staging.{e.name}")[0][0] for e in ENTITIES}


def run(inbox, data, day, **options):
    return load.process_delivery(db_settings("ingest"), inbox, data, day, **options)


def rewrite(inbox, day, name, change):
    """Edit a delivered file and make the manifest agree, as a changed source would."""
    path = inbox / day / name
    lines = change(path.read_text().splitlines(keepends=True))
    path.write_bytes("".join(lines).encode())
    manifest_path = inbox / day / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    item = next(f for f in manifest["files"] if f["name"] == name)
    header = 1 if name.endswith(".csv") else 0
    item.update(rows=len(lines) - header, bytes=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())  # fmt: skip
    manifest_path.write_text(json.dumps(manifest))


def delivery_state(day):
    return query("SELECT state, failure_class FROM ops.delivery WHERE delivery_id = %s", (day,))


def test_committed_staging_migration_matches_the_contracts():
    assert (ROOT / "migrations" / "0002_staging.sql").read_text() == staging_ddl()
    assert (ROOT / "migrations" / "0005_procurement.sql").read_text() == staging_ddl(2)


def test_migrating_twice_changes_nothing(migrated):
    assert migrate(db_settings("migrator")) == []


def test_every_delivery_loads_and_counts_reconcile(clean_db, inbox, tmp_path):
    results = load.process_inbox(db_settings("ingest"), inbox, tmp_path / "data")
    assert [r["outcome"] for r in results] == ["loaded"] * 14
    expected = Counter()
    for manifest in inbox.glob("*/manifest.json"):
        for item in json.loads(manifest.read_text())["files"]:
            expected[item["name"].split(".")[0]] += item["rows"]
    assert staging_counts() == dict(expected)
    assert query("SELECT count(*) FROM ops.rejection") == [(0,)]
    assert query(
        "SELECT sum(source_rows) = sum(accepted_rows + rejected_rows), sum(source_rows) "
        "FROM ops.delivery"
    ) == [(True, sum(expected.values()))]
    parquet = sum(
        pq.read_metadata(p).num_rows for p in (tmp_path / "data" / "validated").rglob("*.parquet")
    )
    assert parquet == sum(expected.values())


def test_quarantine_holds_exactly_the_injected_defects(clean_db, dirty_inbox, tmp_path):
    load.process_inbox(db_settings("ingest"), dirty_inbox, tmp_path)
    truth = json.loads((dirty_inbox / "_truth" / "defects.json").read_text())
    expected = Counter((t["delivery_id"], t["entity"], RULE_FOR_DEFECT[t["kind"]]) for t in truth)
    actual = Counter(query("SELECT delivery_id, entity, rule FROM ops.rejection"))
    assert actual == expected
    lines = [
        json.loads(line)
        for path in (tmp_path / "quarantine").rglob("*.jsonl")
        for line in path.read_text().splitlines()
    ]
    assert len(lines) == len(truth)
    assert all(item["record"] and item["line"] and item["rule"] for item in lines)


def test_defects_do_not_change_what_is_loaded(clean_db, clean_inbox, dirty_inbox, tmp_path):
    load.process_inbox(db_settings("ingest"), clean_inbox, tmp_path / "a")
    clean = staging_counts()
    with connect(db_settings("migrator")) as conn:
        conn.execute(
            f"TRUNCATE {', '.join('staging.' + e.name for e in ENTITIES)}, "
            "ops.rejection, ops.delivery_file, ops.delivery"
        )
    load.process_inbox(db_settings("ingest"), dirty_inbox, tmp_path / "b")
    assert staging_counts() == clean


def test_running_again_adds_nothing(clean_db, inbox, tmp_path):
    load.process_inbox(db_settings("ingest"), inbox, tmp_path)
    before = staging_counts()
    again = load.process_inbox(db_settings("ingest"), inbox, tmp_path)
    assert {r["outcome"] for r in again} == {"already_loaded"}
    # A scheduled run repeats daily, so finding nothing new must not grow the history.
    assert query("SELECT count(*) FROM ops.run") == [(14,)]
    run(inbox, tmp_path, "2026-01-03", reprocess=True)
    assert staging_counts() == before


def test_changed_content_for_a_loaded_delivery_is_a_conflict(clean_db, inbox, tmp_path):
    run(inbox, tmp_path, "2026-01-01")
    before = staging_counts()
    rewrite(inbox, "2026-01-01", "orders.csv", lambda lines: lines[:-1])
    result = run(inbox, tmp_path, "2026-01-01")
    assert (result["outcome"], result["failure_class"]) == ("failed", "conflict")
    assert staging_counts() == before
    assert delivery_state("2026-01-01") == [("loaded", None)]


def test_a_correction_arrives_as_a_new_delivery(clean_db, inbox, tmp_path):
    run(inbox, tmp_path, "2026-01-01")
    folder = inbox / "2026-01-01-fix1"
    folder.mkdir()
    header, first = (inbox / "2026-01-01" / "regions.csv").read_text().splitlines()[:2]
    region, _, _ = first.split(",")
    data = f"{header}\n{region},Renamed,2026-01-01T12:00:00Z\n".encode()
    (folder / "regions.csv").write_bytes(data)
    (folder / "manifest.json").write_text(json.dumps({
        "delivery_id": folder.name, "contract_version": 1,
        "files": [{"name": "regions.csv", "rows": 1, "bytes": len(data),
                   "sha256": hashlib.sha256(data).hexdigest()}]}))  # fmt: skip
    assert run(inbox, tmp_path, folder.name)["outcome"] == "loaded"
    assert query("SELECT count(*) FROM staging.regions WHERE region_id = %s", (region,)) == [(2,)]


def test_the_same_version_with_other_values_is_quarantined(clean_db, inbox, tmp_path):
    run(inbox, tmp_path, "2026-01-01")
    folder = inbox / "2026-01-01-fix2"
    folder.mkdir()
    header, first = (inbox / "2026-01-01" / "regions.csv").read_text().splitlines()[:2]
    region, name, stamp = first.split(",")
    # The first version in a file wins; it is then compared with what is already loaded.
    data = f"{header}\n{region},{name},{stamp}\n{region},Other,{stamp}\n".encode()
    (folder / "regions.csv").write_bytes(data)
    (folder / "manifest.json").write_text(json.dumps({
        "delivery_id": folder.name, "contract_version": 1,
        "files": [{"name": "regions.csv", "rows": 2, "bytes": len(data),
                   "sha256": hashlib.sha256(data).hexdigest()}]}))  # fmt: skip
    run(inbox, tmp_path, folder.name, max_reject_ratio=1.0)
    assert sorted(query("SELECT rule FROM ops.rejection")) == [
        ("conflicting_version",),
        ("duplicate_row",),
    ]


def test_too_many_bad_rows_fail_the_delivery_but_keep_the_evidence(clean_db, inbox, tmp_path):
    def corrupt(lines):
        return [lines[0]] + [line.replace("USD", "EUR") for line in lines[1:]]

    rewrite(inbox, "2026-01-01", "orders.csv", corrupt)
    rewrite(inbox, "2026-01-01", "products.csv", corrupt)
    result = run(inbox, tmp_path, "2026-01-01")
    assert (result["outcome"], result["failure_class"]) == ("failed", "quality_threshold")
    assert sum(staging_counts().values()) == 0
    assert delivery_state("2026-01-01") == [("failed", "quality_threshold")]
    assert (tmp_path / "quarantine" / "2026-01-01" / "orders.jsonl").is_file()


def test_a_changed_schema_fails_the_delivery(clean_db, inbox, tmp_path):
    rewrite(inbox, "2026-01-01", "orders.csv",
            lambda lines: [lines[0].replace("status", "state"), *lines[1:]])  # fmt: skip
    result = run(inbox, tmp_path, "2026-01-01")
    assert result["failure_class"] == "schema_error"
    assert sum(staging_counts().values()) == 0


def test_a_row_count_that_disagrees_with_the_manifest_fails(clean_db, inbox, tmp_path):
    manifest_path = inbox / "2026-01-01" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["files"][0]["rows"] += 1
    manifest_path.write_text(json.dumps(manifest))
    assert run(inbox, tmp_path, "2026-01-01")["failure_class"] == "integrity_error"
    assert sum(staging_counts().values()) == 0


def test_processing_stops_at_the_first_failed_delivery(clean_db, inbox, tmp_path):
    (inbox / "2026-01-03" / "orders.csv").write_bytes(b"")
    results = load.process_inbox(db_settings("ingest"), inbox, tmp_path)
    assert [r["outcome"] for r in results] == ["loaded", "loaded", "failed"]


def test_interruption_leaves_nothing_half_loaded_and_retry_works(
    clean_db, inbox, tmp_path, monkeypatch
):
    def die(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(load, "_write_validated", die)
        with pytest.raises(KeyboardInterrupt):
            run(inbox, tmp_path, "2026-01-01")
    assert sum(staging_counts().values()) == 0
    assert delivery_state("2026-01-01") == []
    assert query("SELECT outcome, finished_at FROM ops.run") == [(None, None)]
    assert run(inbox, tmp_path, "2026-01-01")["outcome"] == "loaded"


def test_database_failure_is_classified_and_nothing_is_kept(clean_db, inbox, tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise psycopg.errors.DiskFull("simulated")

    with monkeypatch.context() as patched:
        patched.setattr(load, "_write_validated", broken)
        result = run(inbox, tmp_path, "2026-01-01")
    assert result["failure_class"] == "database_error"
    assert sum(staging_counts().values()) == 0


def test_two_runs_at_once_load_the_delivery_exactly_once(clean_db, inbox, tmp_path):
    outcomes, barrier = [], threading.Barrier(2)

    def go():
        barrier.wait()
        outcomes.append(run(inbox, tmp_path, "2026-01-01")["outcome"])

    threads = [threading.Thread(target=go) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert sorted(outcomes) == ["already_loaded", "loaded"]
    assert query("SELECT count(*) = count(DISTINCT region_id) FROM staging.regions") == [(True,)]


def test_running_out_of_space_fails_cleanly_and_can_be_retried(
    clean_db, inbox, tmp_path, monkeypatch
):
    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    day = sorted(p.name for p in inbox.iterdir() if p.name[0].isdigit())[0]
    settings, data = db_settings("ingest"), tmp_path / "data"
    monkeypatch.setattr(load.pq, "write_table", full)  # the last write before the commit
    failed = load.process_delivery(settings, inbox, data, day)
    assert (failed["outcome"], failed["failure_class"]) == ("failed", "storage_error")
    assert set(staging_counts().values()) == {0}  # nothing half loaded
    assert query("SELECT count(*) FROM ops.run WHERE finished_at IS NULL") == [(0,)]
    assert list(data.glob("*/.building-*")) == []  # and no partial folder left to fill the disk
    monkeypatch.undo()
    assert load.process_delivery(settings, inbox, data, day)["outcome"] == "loaded"
