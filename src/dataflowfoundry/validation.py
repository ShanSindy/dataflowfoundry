"""Turn delivered text into typed rows, or say exactly why not.

Two kinds of failure: FileError means the file cannot be trusted and the whole delivery stops;
RowError means one record is quarantined with the rule it broke.
"""

import csv
import json
import re
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from dataflowfoundry.contracts import Entity, Field
from dataflowfoundry.money import parse_cents

MAX_INT = 2_000_000_000
MAX_TEXT = 200
MAX_LINE = 65_536  # characters; a contract record is a few hundred
_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
_INTEGER = re.compile(r"-?\d{1,12}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


class FileError(Exception):
    pass


class RowError(Exception):
    def __init__(self, rule: str, detail: str) -> None:
        super().__init__(f"{rule}: {detail}")
        self.rule = rule
        self.detail = detail


def column_name(field: Field) -> str:
    return f"{field.name}_cents" if field.type == "money" else field.name


def _value(field: Field, raw: Any) -> Any:
    if raw is None or raw == "":
        if field.nullable:
            return None
        raise RowError("missing_required", field.name)
    if field.type == "int":
        if type(raw) is int:  # bool is not an integer here
            number = raw
        elif isinstance(raw, str) and _INTEGER.fullmatch(raw):
            number = int(raw)
        else:
            raise RowError("bad_integer", field.name)
        if field.minimum is not None and number < field.minimum:
            raise RowError("below_minimum", field.name)
        if abs(number) > MAX_INT:
            raise RowError("above_maximum", field.name)
        return number
    if not isinstance(raw, str):
        raise RowError("bad_type", field.name)
    if field.type == "money":
        try:
            cents = parse_cents(raw)
        except ValueError:
            raise RowError("bad_money", field.name) from None
        if field.minimum is not None and cents < field.minimum:
            raise RowError("below_minimum", field.name)
        return cents
    if field.type == "id":
        if not _ID.fullmatch(raw):
            raise RowError("bad_id", field.name)
        return raw
    if field.type == "date":
        try:
            if not _DATE.fullmatch(raw):
                raise ValueError
            return date.fromisoformat(raw)
        except ValueError:
            raise RowError("bad_date", field.name) from None
    if field.type == "timestamp":
        try:
            if not _TIMESTAMP.fullmatch(raw):
                raise ValueError
            return datetime.fromisoformat(raw).astimezone(UTC)
        except ValueError:
            raise RowError("bad_timestamp", field.name) from None
    if field.type == "enum":
        if raw not in field.choices:
            raise RowError("unknown_value", field.name)
        return raw
    if field.type == "currency":
        if raw != "USD":
            raise RowError("unsupported_currency", f"{field.name}: only USD is accepted")
        return raw
    if len(raw) > MAX_TEXT or not raw.isprintable():
        raise RowError("bad_text", field.name)
    return raw


def check_row(entity: Entity, row: Mapping[str, Any], delivery_date: date) -> dict[str, Any]:
    clean = {column_name(f): _value(f, row.get(f.name)) for f in entity.fields}
    if clean["updated_at"].date() > delivery_date:
        raise RowError("from_the_future", "updated_at is after the delivery date")
    name = entity.name
    if name == "order_items":
        if clean["discount_amount_cents"] > clean["unit_price_cents"] * clean["quantity"]:
            raise RowError("discount_exceeds_line", "discount_amount")
    elif name == "shipments":
        if clean["delivered_at"] and clean["delivered_at"] < clean["shipped_at"]:
            raise RowError("delivered_before_shipped", "delivered_at")
    elif name == "inventory_movements":
        quantity, kind = clean["quantity"], clean["movement_type"]
        wrong = {
            "receipt": quantity <= 0,
            "return": quantity <= 0,
            "shipment": quantity >= 0,
            "adjustment": quantity == 0,
        }
        if wrong[kind]:
            raise RowError("wrong_sign", f"quantity for {kind}")
    elif name == "purchase_order_lines":
        if clean["cancelled_quantity"] > clean["ordered_quantity"]:
            raise RowError("cancelled_exceeds_ordered", "cancelled_quantity")
    elif name == "inbound_shipments":
        if clean["received_at"] and clean["received_at"] < clean["dispatched_at"]:
            raise RowError("received_before_dispatched", "received_at")
        if clean["received_at"] and clean["received_at"] > clean["updated_at"]:
            raise RowError("received_after_update", "received_at")
    elif name == "inventory_snapshots" and clean["snapshot_date"] > delivery_date:
        raise RowError("from_the_future", "snapshot_date is after the delivery date")
    return clean


def read_rows(entity: Entity, path: Path) -> Iterator[tuple[int, dict[str, Any] | RowError]]:
    """Yield (line number, raw row or RowError). Raise FileError if the file is unusable."""
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            if entity.format == "csv":
                reader = csv.reader(handle, strict=True)
                header = next(reader, [])
                if tuple(header) != entity.columns:
                    raise FileError(
                        f"{path.name}: columns differ from the contract "
                        f"(missing {sorted(set(entity.columns) - set(header))}, "
                        f"unexpected {len(set(header) - set(entity.columns))})"
                    )
                for values in reader:
                    if len(values) != len(header):
                        yield reader.line_num, RowError("wrong_field_count", str(len(values)))
                    else:
                        yield reader.line_num, dict(zip(header, values, strict=True))
                return
            lines = iter(lambda: handle.readline(MAX_LINE + 1), "")
            for number, line in enumerate(lines, start=1):
                if len(line) > MAX_LINE:
                    raise FileError(f"{path.name}: line {number} is longer than {MAX_LINE}")
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    row = None
                if not isinstance(row, dict):
                    yield number, RowError("bad_json", "line is not a JSON object")
                elif set(row) - set(entity.columns):
                    yield number, RowError("unexpected_fields", "fields outside the contract")
                else:
                    yield number, row
    except (UnicodeDecodeError, csv.Error) as error:
        raise FileError(f"{path.name}: {type(error).__name__}") from None
