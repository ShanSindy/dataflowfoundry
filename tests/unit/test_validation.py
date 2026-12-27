from datetime import UTC, date, datetime

import pytest

from dataflowfoundry.contracts import BY_NAME
from dataflowfoundry.validation import FileError, RowError, check_row, read_rows

DAY = date(2026, 1, 5)

ITEM = {"order_id": "O1", "line_number": "1", "product_id": "P1", "quantity": "2",
        "unit_price": "10.00", "discount_amount": "1.50",
        "updated_at": "2026-01-05T08:00:00Z"}  # fmt: skip
SHIPMENT = {"shipment_id": "SH1", "order_id": "O1", "warehouse_id": "W1", "carrier": "northline",
            "shipped_at": "2026-01-04T10:00:00Z", "promised_delivery_date": "2026-01-07",
            "delivered_at": "", "updated_at": "2026-01-04T10:00:00Z"}  # fmt: skip
MOVEMENT = {"movement_id": "M1", "warehouse_id": "W1", "product_id": "P1",
            "movement_type": "receipt", "quantity": 5, "occurred_at": "2026-01-05T06:00:00Z",
            "updated_at": "2026-01-05T06:00:00Z"}  # fmt: skip
PO_LINE = {"po_id": "PO1", "line_number": "1", "product_id": "P1", "ordered_quantity": "5",
           "cancelled_quantity": "0", "expected_date": "2026-01-09",
           "updated_at": "2026-01-05T08:00:00Z"}  # fmt: skip
INBOUND = {"inbound_id": "IN1", "po_id": "PO1", "warehouse_id": "W1",
           "dispatched_at": "2026-01-04T05:00:00Z", "received_at": "",
           "updated_at": "2026-01-04T05:00:00Z"}  # fmt: skip


def check(entity, row):
    return check_row(BY_NAME[entity], row, DAY)


def test_values_are_typed_and_money_becomes_cents():
    clean = check("order_items", ITEM)
    assert clean["unit_price_cents"] == 1000
    assert clean["discount_amount_cents"] == 150
    assert clean["quantity"] == 2
    assert clean["updated_at"] == datetime(2026, 1, 5, 8, tzinfo=UTC)


def test_an_empty_nullable_value_is_null():
    assert check("shipments", SHIPMENT)["delivered_at"] is None


@pytest.mark.parametrize(
    ("entity", "row", "change", "rule"),
    [
        ("order_items", ITEM, {"order_id": ""}, "missing_required"),
        ("order_items", ITEM, {"order_id": "O1; DROP TABLE x"}, "bad_id"),
        ("order_items", ITEM, {"order_id": "O" * 41}, "bad_id"),
        ("order_items", ITEM, {"quantity": "2.5"}, "bad_integer"),
        ("order_items", ITEM, {"quantity": "-3"}, "below_minimum"),
        ("order_items", ITEM, {"quantity": "0"}, "below_minimum"),
        ("order_items", ITEM, {"quantity": "3000000000"}, "above_maximum"),
        ("order_items", ITEM, {"unit_price": "12.3.4"}, "bad_money"),
        ("order_items", ITEM, {"unit_price": "-1.00"}, "bad_money"),
        ("order_items", ITEM, {"discount_amount": "20.01"}, "discount_exceeds_line"),
        ("order_items", ITEM, {"updated_at": "2026-13-40T99:00:00Z"}, "bad_timestamp"),
        ("order_items", ITEM, {"updated_at": "2026-01-05 08:00:00"}, "bad_timestamp"),
        ("order_items", ITEM, {"updated_at": "2026-01-06T00:00:00Z"}, "from_the_future"),
        ("shipments", SHIPMENT, {"carrier": "teleported"}, "unknown_value"),
        ("shipments", SHIPMENT, {"delivered_at": "2000-01-01T00:00:00Z"},
         "delivered_before_shipped"),
        ("shipments", SHIPMENT, {"promised_delivery_date": "2026-02-30"}, "bad_date"),
        ("purchase_order_lines", PO_LINE, {"cancelled_quantity": "6"},
         "cancelled_exceeds_ordered"),
        ("purchase_order_lines", PO_LINE, {"ordered_quantity": "0"}, "below_minimum"),
        ("inbound_shipments", INBOUND, {"received_at": "2026-01-03T06:00:00Z"},
         "received_before_dispatched"),
        ("inbound_shipments", INBOUND, {"received_at": "2026-01-05T06:00:00Z"},
         "received_after_update"),
        ("inventory_movements", MOVEMENT, {"quantity": -5}, "wrong_sign"),
        ("inventory_movements", MOVEMENT, {"movement_type": "shipment"}, "wrong_sign"),
        ("inventory_movements", MOVEMENT, {"quantity": True}, "bad_integer"),
        ("inventory_movements", MOVEMENT, {"quantity": 5.0}, "bad_integer"),
        ("inventory_movements", MOVEMENT, {"movement_id": None}, "missing_required"),
    ],
)  # fmt: skip
def test_each_invalid_value_is_rejected_by_a_named_rule(entity, row, change, rule):
    with pytest.raises(RowError) as error:
        check(entity, {**row, **change})
    assert error.value.rule == rule


def test_only_usd_is_accepted():
    product = {"product_id": "P1", "sku": "S", "product_name": "N", "category_id": "C1",
               "supplier_id": "S1", "list_price": "5.00", "unit_cost": "2.00", "currency": "EUR",
               "updated_at": "2026-01-05T00:00:00Z"}  # fmt: skip
    with pytest.raises(RowError, match="USD"):
        check("products", product)


def test_csv_rows_keep_their_line_numbers_and_short_rows_are_row_errors(tmp_path):
    path = tmp_path / "regions.csv"
    path.write_text("region_id,region_name,updated_at\nR1,North,2026-01-01T00:00:00Z\nR2,South\n")
    rows = list(read_rows(BY_NAME["regions"], path))
    assert rows[0][0] == 2 and rows[0][1]["region_id"] == "R1"
    assert rows[1][0] == 3 and isinstance(rows[1][1], RowError)


@pytest.mark.parametrize(
    "header",
    ["region_id,region_name", "region_id,region_name,updated_at,extra", "a,b,c", ""],
)
def test_a_changed_header_fails_the_whole_file(tmp_path, header):
    path = tmp_path / "regions.csv"
    path.write_text(header + "\n")
    with pytest.raises(FileError, match="columns"):
        list(read_rows(BY_NAME["regions"], path))


def test_bytes_that_are_not_utf8_fail_the_whole_file(tmp_path):
    path = tmp_path / "regions.csv"
    path.write_bytes(b"region_id,region_name,updated_at\nR1,\xff\xfe,x\n")
    with pytest.raises(FileError):
        list(read_rows(BY_NAME["regions"], path))


def test_bad_json_line_and_unexpected_json_field_are_row_errors(tmp_path):
    path = tmp_path / "returns.jsonl"
    path.write_text('{"return_id": \n[1]\n{"surprise": 1}\n')
    rows = list(read_rows(BY_NAME["returns"], path))
    assert [r.rule for _, r in rows] == ["bad_json", "bad_json", "unexpected_fields"]


@pytest.mark.parametrize(
    "line",
    ["[" * 60_000, '{"quantity": ' + "9" * 10_000 + "}"],
    ids=["deeply-nested", "enormous-integer"],
)
def test_hostile_json_is_a_rejected_row_not_a_crash(tmp_path, line):
    path = tmp_path / "returns.jsonl"
    path.write_text(line + "\n", encoding="utf-8")
    ((number, error),) = list(read_rows(BY_NAME["returns"], path))
    assert number == 1
    assert isinstance(error, RowError) and error.rule == "bad_json"


def test_a_line_longer_than_the_limit_fails_the_file_without_being_loaded_whole(tmp_path):
    path = tmp_path / "returns.jsonl"
    path.write_text('{"return_id": "' + "a" * 70_000 + '"}\n', encoding="utf-8")
    with pytest.raises(FileError, match="line 1 is longer"):
        list(read_rows(BY_NAME["returns"], path))
