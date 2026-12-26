import csv
import hashlib
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal

import pytest

from dataflowfoundry.contracts import BY_NAME, ENTITIES
from dataflowfoundry.generator import PROFILES, generate


def read(path, entity):
    with path.open(newline="", encoding="utf-8") as handle:
        if entity.format == "csv":
            reader = csv.DictReader(handle)
            assert tuple(reader.fieldnames) == entity.columns
            return list(reader)
        return [json.loads(line) for line in handle]


def load_all(inbox):
    """entity -> every delivered row, in delivery order."""
    rows = defaultdict(list)
    for delivery in sorted(p for p in inbox.iterdir() if not p.name.startswith("_")):
        for entity in ENTITIES:
            path = delivery / entity.filename
            if path.exists():
                rows[entity.name] += read(path, entity)
    return rows


def latest(rows, entity):
    """Current version of each business key (greatest updated_at)."""
    current = {}
    for row in rows[entity]:
        key = tuple(str(row[k]) for k in BY_NAME[entity].key)
        if key not in current or row["updated_at"] >= current[key]["updated_at"]:
            current[key] = row
    return current


def tree_hash(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.fixture(scope="module")
def inbox(tmp_path_factory):
    root = tmp_path_factory.mktemp("inbox")
    generate(root, PROFILES["fixture"], seed=7)
    return root


@pytest.fixture(scope="module")
def rows(inbox):
    return load_all(inbox)


def test_same_seed_gives_identical_bytes_and_another_seed_does_not(inbox, tmp_path):
    generate(tmp_path / "again", PROFILES["fixture"], seed=7)
    generate(tmp_path / "other", PROFILES["fixture"], seed=8)
    assert tree_hash(tmp_path / "again") == tree_hash(inbox)
    assert tree_hash(tmp_path / "other") != tree_hash(inbox)


def test_one_delivery_per_business_date(inbox):
    names = sorted(p.name for p in inbox.iterdir() if not p.name.startswith("_"))
    assert len(names) == PROFILES["fixture"].days
    assert names[0] == "2026-01-01"


def test_every_entity_has_data(rows):
    assert {name for name, items in rows.items() if items} == {e.name for e in ENTITIES}


def test_manifest_matches_the_files(inbox):
    for delivery in (p for p in inbox.iterdir() if not p.name.startswith("_")):
        manifest = json.loads((delivery / "manifest.json").read_text())
        assert manifest["delivery_id"] == delivery.name
        listed = {f["name"] for f in manifest["files"]}
        assert listed == {p.name for p in delivery.iterdir()} - {"manifest.json"}
        for item in manifest["files"]:
            data = (delivery / item["name"]).read_bytes()
            assert item["sha256"] == hashlib.sha256(data).hexdigest()
            assert item["bytes"] == len(data)
            entity = BY_NAME[item["name"].split(".")[0]]
            assert item["rows"] == len(read(delivery / item["name"], entity))


def test_a_key_never_has_two_versions_with_the_same_timestamp(rows):
    for name, items in rows.items():
        seen = {(tuple(str(r[k]) for k in BY_NAME[name].key), r["updated_at"]) for r in items}
        assert len(seen) == len(items), name


def test_references_resolve(rows):
    keys = {e.name: {str(r[e.key[0]]) for r in rows[e.name]} for e in ENTITIES}
    for entity in ENTITIES:
        for field in entity.fields:
            if field.references:
                missing = {str(r[field.name]) for r in rows[entity.name]} - keys[field.references]
                assert not missing, f"{entity.name}.{field.name}"
    lines = set(latest(rows, "order_items"))
    for name in ("shipment_items", "returns"):
        assert {(r["order_id"], str(r["line_number"])) for r in rows[name]} <= lines


def test_money_has_exactly_two_decimals_and_discount_never_exceeds_the_line(rows):
    for row in rows["order_items"]:
        for column in ("unit_price", "discount_amount"):
            assert Decimal(row[column]).as_tuple().exponent == -2
        gross = Decimal(row["unit_price"]) * int(row["quantity"])
        assert Decimal(0) <= Decimal(row["discount_amount"]) <= gross


def test_events_happen_in_a_possible_order(rows):
    orders = latest(rows, "orders")
    shipments = latest(rows, "shipments")
    for shipment in shipments.values():
        assert shipment["shipped_at"] >= orders[(shipment["order_id"],)]["ordered_at"]
        if shipment["delivered_at"]:
            assert shipment["delivered_at"] >= shipment["shipped_at"]
    first_delivery = {}
    for s in shipments.values():
        if s["delivered_at"]:
            current = first_delivery.get(s["order_id"], s["delivered_at"])
            first_delivery[s["order_id"]] = min(current, s["delivered_at"])
    for item in rows["returns"]:
        assert item["returned_at"] >= first_delivery[item["order_id"]]


def test_shipped_and_returned_quantities_stay_within_the_order(rows):
    ordered = {k: int(v["quantity"]) for k, v in latest(rows, "order_items").items()}
    shipped, returned = defaultdict(int), defaultdict(int)
    for row in latest(rows, "shipment_items").values():
        shipped[(row["order_id"], str(row["line_number"]))] += int(row["quantity"])
    for row in latest(rows, "returns").values():
        returned[(row["order_id"], str(row["line_number"]))] += int(row["quantity"])
    assert all(quantity <= ordered[key] for key, quantity in shipped.items())
    assert all(quantity <= shipped[key] for key, quantity in returned.items())


def test_cancelled_orders_never_ship(rows):
    cancelled = {k[0] for k, v in latest(rows, "orders").items() if v["status"] == "cancelled"}
    assert cancelled
    assert not cancelled & {r["order_id"] for r in rows["shipments"]}


def test_order_status_agrees_with_shipped_quantities(rows):
    ordered, shipped = defaultdict(int), defaultdict(int)
    for row in latest(rows, "order_items").values():
        ordered[row["order_id"]] += int(row["quantity"])
    for row in latest(rows, "shipment_items").values():
        shipped[row["order_id"]] += int(row["quantity"])
    for (order_id,), order in latest(rows, "orders").items():
        quantity = shipped[order_id]
        expected = {
            "placed": quantity == 0,
            "cancelled": quantity == 0,
            "partially_shipped": 0 < quantity < ordered[order_id],
            "shipped": quantity == ordered[order_id],
        }
        assert expected[order["status"]], (order_id, order["status"], quantity)


def test_snapshots_equal_previous_stock_plus_the_days_movements(rows):
    moved = defaultdict(int)
    for row in rows["inventory_movements"]:
        moved[(row["occurred_at"][:10], row["warehouse_id"], row["product_id"])] += row["quantity"]
    stock = defaultdict(int)
    for row in sorted(rows["inventory_snapshots"], key=lambda r: r["snapshot_date"]):
        place = (row["warehouse_id"], row["product_id"])
        stock[place] += moved[(row["snapshot_date"], *place)]
        assert int(row["on_hand"]) == stock[place] >= 0


def test_some_orders_ship_in_parts_and_some_records_arrive_late(inbox, rows):
    shipments_per_order = defaultdict(set)
    for row in rows["shipments"]:
        shipments_per_order[row["order_id"]].add(row["shipment_id"])
    assert any(len(ids) > 1 for ids in shipments_per_order.values())
    late = [
        row
        for delivery in inbox.iterdir()
        if not delivery.name.startswith("_") and (delivery / "returns.jsonl").exists()
        for row in read(delivery / "returns.jsonl", BY_NAME["returns"])
        if row["updated_at"][:10] < delivery.name
    ]
    assert late


def test_defects_are_extra_rows_and_every_one_is_recorded(inbox, rows, tmp_path):
    generate(tmp_path, PROFILES["fixture"], seed=7, defects=True)
    dirty = load_all(tmp_path)
    truth = json.loads((tmp_path / "_truth" / "defects.json").read_text())
    kinds = {item["kind"] for item in truth}
    assert kinds >= {
        "missing_required", "bad_timestamp", "bad_money", "negative_quantity",
        "unknown_reference", "unknown_enum", "duplicate_row", "delivered_before_shipped",
    }  # fmt: skip
    for name, clean_rows in rows.items():
        added = sum(1 for item in truth if item["entity"] == name)
        assert len(dirty[name]) == len(clean_rows) + added, name
        remaining = [json.dumps(r, sort_keys=True) for r in dirty[name]]
        for row in clean_rows:
            remaining.remove(json.dumps(row, sort_keys=True))


def test_existing_output_is_never_overwritten(tmp_path):
    generate(tmp_path, PROFILES["fixture"], seed=7)
    before = tree_hash(tmp_path)
    with pytest.raises(FileExistsError):
        generate(tmp_path, PROFILES["fixture"], seed=9)
    assert tree_hash(tmp_path) == before


def test_each_defect_is_made_from_a_valid_row_so_it_breaks_one_rule(tmp_path):
    generate(tmp_path, PROFILES["small"], seed=5, defects=True)
    for path in tmp_path.glob("2026-*/order_items.csv"):
        for row in read(path, BY_NAME["order_items"]):
            broken = [
                row["unit_price"] == "12.3.4",
                int(row["quantity"]) < 0,
                row["product_id"] == "P999999",
            ]
            assert sum(broken) <= 1, row


@pytest.fixture(scope="module")
def buying(tmp_path_factory):
    """Large enough for every procurement exception to occur."""
    root = tmp_path_factory.mktemp("buying")
    generate(root, PROFILES["small"], seed=7)
    return root, load_all(root)


PROCUREMENT = tuple(e.name for e in ENTITIES if e.since == 2)


def test_contract_version_1_has_no_procurement_files(tmp_path):
    generate(tmp_path, PROFILES["fixture"], seed=7, contract=1)
    rows = load_all(tmp_path)
    assert not any(rows[name] for name in PROCUREMENT)
    manifest = json.loads((tmp_path / "2026-01-05" / "manifest.json").read_text())
    assert manifest["contract_version"] == 1


def test_confirmed_receipts_are_stock_that_really_arrived(buying):
    _, rows = buying
    moved = defaultdict(int)
    for row in rows["inventory_movements"]:
        if row["movement_type"] == "receipt" and row["occurred_at"][:10] > "2026-01-01":
            moved[(row["occurred_at"][:10], row["warehouse_id"], row["product_id"])] += row[
                "quantity"
            ]
    lines = latest(rows, "purchase_order_lines")
    headers = latest(rows, "inbound_shipments")
    confirmed = defaultdict(int)
    for item in latest(rows, "inbound_shipment_items").values():
        header = headers[(item["inbound_id"],)]
        if header["received_at"]:
            product = lines[(item["po_id"], item["line_number"])]["product_id"]
            day = header["received_at"][:10]
            confirmed[(day, header["warehouse_id"], product)] += int(item["quantity"])
    # Movements also hold the few arrivals that were never confirmed, so never fewer.
    assert all(moved[key] >= quantity for key, quantity in confirmed.items())
    explained = sum(confirmed.values()) / sum(moved.values())
    assert 0.95 < explained <= 1


def test_every_procurement_exception_occurs_as_valid_data(buying):
    _, rows = buying
    orders = latest(rows, "purchase_orders")
    lines = latest(rows, "purchase_order_lines")
    headers = latest(rows, "inbound_shipments")
    received, shipments = defaultdict(int), defaultdict(set)
    for item in latest(rows, "inbound_shipment_items").values():
        key = (item["po_id"], item["line_number"])
        shipments[key].add(item["inbound_id"])
        if headers[(item["inbound_id"],)]["received_at"]:
            received[key] += int(item["quantity"])
    closed = [k for k, v in lines.items() if orders[(k[0],)]["status"] == "closed"]
    committed = {
        k: int(v["ordered_quantity"]) - int(v["cancelled_quantity"]) for k, v in lines.items()
    }
    first = {}
    for row in rows["purchase_order_lines"]:
        key = (row["po_id"], str(row["line_number"]))
        first.setdefault(key, row["expected_date"])

    assert any(received[k] < committed[k] for k in closed), "short"
    assert any(received[k] > committed[k] for k in closed), "over"
    assert any(len(ids) > 1 for ids in shipments.values()), "partial"
    assert any(int(v["cancelled_quantity"]) for v in lines.values()), "cancelled"
    assert any(v["status"] == "cancelled" for v in orders.values()), "cancelled order"
    assert any(v["status"] == "open" for v in orders.values()), "open order"
    assert any(v["expected_date"] != first[(k[0], k[1])] for k, v in lines.items()), "revised"
    assert any(
        h["received_at"] and h["received_at"][:10] < lines_due(rows, h) for h in headers.values()
    ), "early"
    assert any(
        h["received_at"] and h["received_at"][:10] > lines_due(rows, h) for h in headers.values()
    ), "late"
    warehouses = defaultdict(set)
    for row in rows["purchase_orders"]:
        warehouses[row["po_id"]].add(row["warehouse_id"])
    assert any(len(used) > 1 for used in warehouses.values()), "redirected"


def lines_due(rows, shipment):
    """The first expected date ever given on the shipment's order."""
    return next(
        r["expected_date"] for r in rows["purchase_order_lines"] if r["po_id"] == shipment["po_id"]
    )


def test_suppliers_differ_in_how_long_they_take(buying):
    _, rows = buying
    orders = latest(rows, "purchase_orders")
    days = defaultdict(list)
    for header in latest(rows, "inbound_shipments").values():
        if header["received_at"]:
            order = orders[(header["po_id"],)]
            taken = date.fromisoformat(header["received_at"][:10]) - date.fromisoformat(
                order["ordered_at"][:10]
            )
            days[order["supplier_id"]].append(taken.days)
    means = [sum(v) / len(v) for v in days.values()]
    assert max(means) - min(means) > 2
