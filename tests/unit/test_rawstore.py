import json
import os

import pytest

from dataflowfoundry.generator import PROFILES, generate
from dataflowfoundry.rawstore import DeliveryError, read_delivery, store

DAY = "2026-01-02"


@pytest.fixture
def inbox(tmp_path):
    generate(tmp_path / "inbox", PROFILES["fixture"], seed=3)
    return tmp_path / "inbox"


def edit_manifest(inbox, change):
    path = inbox / DAY / "manifest.json"
    manifest = json.loads(path.read_text())
    change(manifest)
    path.write_text(json.dumps(manifest))


def failure(inbox, delivery_id=DAY):
    with pytest.raises(DeliveryError) as error:
        read_delivery(inbox, delivery_id)
    return error.value.failure_class


def test_a_complete_delivery_is_copied_read_only_and_unchanged(inbox, tmp_path):
    delivery = read_delivery(inbox, DAY)
    target = store(delivery, tmp_path / "raw")
    for item in delivery.files:
        assert (target / item.name).read_bytes() == (inbox / DAY / item.name).read_bytes()
        assert not os.stat(target / item.name).st_mode & 0o222
    assert store(delivery, tmp_path / "raw") == target  # repeating is harmless


def test_stored_raw_data_is_never_replaced_by_different_content(inbox, tmp_path):
    store(read_delivery(inbox, DAY), tmp_path / "raw")
    path = inbox / DAY / "orders.csv"
    data = path.read_bytes() + b"X,CU000001,W001,2026-01-02T00:00:00Z,2026-01-04,placed,USD,x\n"
    path.write_bytes(data)
    import hashlib

    def update(manifest):
        item = next(f for f in manifest["files"] if f["name"] == "orders.csv")
        item.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), rows=item["rows"] + 1)

    edit_manifest(inbox, update)
    with pytest.raises(DeliveryError) as error:
        store(read_delivery(inbox, DAY), tmp_path / "raw")
    assert error.value.failure_class == "conflict"


@pytest.mark.parametrize("delivery_id", ["..", "../secrets", "2026-01-02/..", ""])
def test_delivery_names_cannot_escape_the_inbox(inbox, delivery_id):
    assert failure(inbox, delivery_id) == "invalid_source"


@pytest.mark.parametrize("delivery_id", ["2026-13-01", "2026-1-2", "2026-01-02\n"])
def test_a_mistyped_name_is_told_apart_from_a_folder_that_is_wrong(inbox, delivery_id):
    assert failure(inbox, delivery_id) == "not_found"
    (inbox / delivery_id).mkdir()
    assert failure(inbox, delivery_id) == "invalid_source"


def test_missing_delivery_and_missing_manifest(inbox):
    assert failure(inbox, "2030-01-01") == "not_found"
    (inbox / DAY / "manifest.json").unlink()
    assert failure(inbox) == "manifest_error"


def test_truncated_file_is_detected(inbox):
    path = inbox / DAY / "orders.csv"
    path.write_bytes(path.read_bytes()[:-20])
    assert failure(inbox) == "integrity_error"


def test_empty_file_is_detected(inbox):
    (inbox / DAY / "orders.csv").write_bytes(b"")
    assert failure(inbox) == "integrity_error"


def test_listed_but_absent_file(inbox):
    (inbox / DAY / "orders.csv").unlink()
    assert failure(inbox) == "integrity_error"


def test_unlisted_file_in_the_folder(inbox):
    (inbox / DAY / "notes.txt").write_text("x")
    assert failure(inbox) == "manifest_error"


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.update(delivery_id="2026-01-03"),
        lambda m: m.update(contract_version=99),
        lambda m: m.update(files=[]),
        lambda m: m["files"][0].update(name="../../evil.csv"),
        lambda m: m["files"].append(dict(m["files"][0])),
        lambda m: m.pop("files"),
    ],
)
def test_a_manifest_that_cannot_be_trusted_is_rejected(inbox, change):
    edit_manifest(inbox, change)
    assert failure(inbox) == "manifest_error"


def test_a_version_1_manifest_cannot_name_a_procurement_file(inbox):
    def change(manifest):
        manifest["contract_version"] = 1
        manifest["files"].append(dict(manifest["files"][0], name="purchase_orders.csv"))

    edit_manifest(inbox, change)
    with pytest.raises(DeliveryError, match="outside contract version 1"):
        read_delivery(inbox, DAY)


def test_manifest_that_is_not_json(inbox):
    (inbox / DAY / "manifest.json").write_text("{")
    assert failure(inbox) == "manifest_error"


def test_symbolic_links_are_not_followed(inbox, tmp_path):
    outside = tmp_path / "outside.csv"
    outside.write_bytes((inbox / DAY / "orders.csv").read_bytes())
    (inbox / DAY / "orders.csv").unlink()
    (inbox / DAY / "orders.csv").symlink_to(outside)
    assert failure(inbox) == "invalid_source"


@pytest.mark.parametrize(
    "text",
    [
        "[" * 100_000,
        '{"delivery_id": "2026-01-02", "contract_version": 1,'
        ' "files": [{"name": "orders.csv", "sha256": "x", "bytes": 1, "rows": Infinity}]}',
    ],
    ids=["deeply-nested", "infinite-number"],
)
def test_a_hostile_manifest_is_a_manifest_error_not_a_crash(inbox, text):
    (inbox / DAY / "manifest.json").write_text(text)
    with pytest.raises(DeliveryError) as error:
        read_delivery(inbox, DAY)
    assert error.value.failure_class == "manifest_error"


def test_an_oversized_manifest_is_refused_even_if_it_is_otherwise_valid(inbox):
    path = inbox / DAY / "manifest.json"
    path.write_text(" " * 1_100_000 + path.read_text())
    assert failure(inbox) == "manifest_error"
