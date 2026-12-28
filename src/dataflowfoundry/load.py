"""Process one delivery: store raw, validate, quarantine, load staging, record the outcome.

Everything that changes the database for a delivery happens in one transaction guarded by an
advisory lock, so a delivery is loaded completely or not at all, and never twice at once.
Statements below build identifiers only from the contracts in this repository, never from input.
"""

import json
import os
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import pyarrow as pa
import pyarrow.parquet as pq

from dataflowfoundry import sources
from dataflowfoundry.config import DbSettings
from dataflowfoundry.contracts import BY_NAME, ENTITIES, Entity
from dataflowfoundry.db import connect
from dataflowfoundry.rawstore import Delivery, DeliveryError, read_delivery, store
from dataflowfoundry.validation import FileError, RowError, check_row, column_name, read_rows

Row = dict[str, Any]
Lines = list[tuple[int, Row]]  # (line number in the source file, typed row)

LOAD_LOCK = 727001
MAX_REJECT_RATIO = 0.05
_ARROW = {"int": pa.int64(), "money": pa.int64(), "date": pa.date32(),
          "timestamp": pa.timestamp("s", tz="UTC")}  # fmt: skip
# Lines that must already exist: (entity) -> (columns, referenced table)
_LINE_REFERENCES = {
    "shipment_items": (("order_id", "line_number"), "order_items"),
    "returns": (("order_id", "line_number"), "order_items"),
    "inbound_shipment_items": (("po_id", "line_number"), "purchase_order_lines"),
}


@dataclass
class Rejection:
    entity: str
    line: int
    rule: str
    detail: str
    record: str


@dataclass
class _Result:
    accepted: dict[str, list[Row]] = field(default_factory=dict)
    rejections: list[Rejection] = field(default_factory=list)
    counts: dict[str, tuple[str, int, int]] = field(default_factory=dict)  # sha, source, rejected
    late: int = 0


def _record_text(raw: Any) -> str:
    return json.dumps(raw, default=str)[:2000]


def _parse_file(entity: Entity, path: Path, delivery: Delivery, out: _Result) -> tuple[int, Lines]:
    """Type and row rules, and duplicates inside the file."""
    seen: dict[tuple[Any, ...], Row] = {}
    good: Lines = []
    total = 0
    for line, raw in read_rows(entity, path):
        total += 1
        try:
            if isinstance(raw, RowError):
                raise raw
            clean = check_row(entity, raw, delivery.business_date)
            key = (*(clean[k] for k in entity.key), clean["updated_at"])
            if key in seen:
                same = seen[key] == clean
                raise RowError("duplicate_row" if same else "conflicting_version", "same file")
            seen[key] = clean
            good.append((line, clean))
        except RowError as error:
            record = _record_text(None if isinstance(raw, RowError) else raw)
            out.rejections.append(Rejection(entity.name, line, error.rule, error.detail, record))
    return total, good


def _check_references(conn: psycopg.Connection, entity: Entity, rows: Lines, out: _Result) -> Lines:
    checks: list[tuple[tuple[str, ...], str]] = [
        ((f.name,), f.references) for f in entity.fields if f.references
    ]
    if entity.name in _LINE_REFERENCES:
        checks.append(_LINE_REFERENCES[entity.name])
    for columns, target in checks:
        wanted = {tuple(row[c] for c in columns) for _, row in rows}
        if not wanted:
            continue
        arrays = [list(values) for values in zip(*wanted, strict=True)]
        cast = ["integer[]" if c == "line_number" else "text[]" for c in columns]
        placeholders = ", ".join(f"%s::{kind}" for kind in cast)
        names = ", ".join(columns)
        query = (
            f"SELECT DISTINCT {names} FROM staging.{target} "  # noqa: S608
            f"WHERE ({names}) IN (SELECT * FROM unnest({placeholders}))"
        )
        known = set(conn.execute(query.encode(), arrays).fetchall())
        kept = []
        for line, row in rows:
            if tuple(row[c] for c in columns) in known:
                kept.append((line, row))
            else:
                out.rejections.append(Rejection(entity.name, line, "unknown_reference",
                                                f"{', '.join(columns)} not in {target}",
                                                _record_text(row)))  # fmt: skip
        rows = kept
    return rows


def _insert(
    conn: psycopg.Connection, entity: Entity, rows: Lines, delivery_id: str, out: _Result
) -> list[Row]:
    """COPY through a temporary table, rejecting versions that another delivery already holds."""
    columns = [column_name(f) for f in entity.fields]
    names = ", ".join([*columns, "delivery_id", "source_line"])
    table = f"staging.{entity.name}"
    conn.execute(f"CREATE TEMP TABLE incoming (LIKE {table}) ON COMMIT DROP".encode())
    with (
        conn.cursor() as cursor,
        cursor.copy(f"COPY incoming ({names}) FROM STDIN".encode()) as copy,
    ):
        for line, row in rows:
            copy.write_row([*(row[c] for c in columns), delivery_id, line])
    match = " AND ".join(f"i.{k} = s.{k}" for k in (*entity.key, "updated_at"))
    same = " AND ".join(f"i.{c} IS NOT DISTINCT FROM s.{c}" for c in columns)
    repeated = conn.execute(
        f"DELETE FROM incoming i USING {table} s WHERE {match} "  # noqa: S608
        f"RETURNING i.source_line, ({same})".encode()
    ).fetchall()
    conn.execute(f"INSERT INTO {table} SELECT * FROM incoming".encode())  # noqa: S608
    conn.execute("DROP TABLE incoming")
    dropped: dict[int, bool] = dict(repeated)
    kept = []
    for line, row in rows:
        if line in dropped:
            rule = "duplicate_row" if dropped[line] else "conflicting_version"
            out.rejections.append(Rejection(entity.name, line, rule, "held by another delivery",
                                            _record_text(row)))  # fmt: skip
        else:
            kept.append(row)
    return kept


def _replace_folder(target: Path, write: Callable[[Path], None]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    building = target.with_name(f".building-{target.name}-{uuid.uuid4().hex}")
    building.mkdir()
    try:
        write(building)
        if target.exists():
            shutil.rmtree(target)
        os.replace(building, target)
    finally:
        if building.exists():  # a partial folder would go on using the space that ran out
            shutil.rmtree(building, ignore_errors=True)


def _write_validated(data_root: Path, delivery_id: str, out: _Result) -> None:
    def write(folder: Path) -> None:
        for name, rows in out.accepted.items():
            schema = pa.schema(
                [(column_name(f), _ARROW.get(f.type, pa.string())) for f in BY_NAME[name].fields]
            )
            pq.write_table(pa.Table.from_pylist(rows, schema=schema), folder / f"{name}.parquet")

    _replace_folder(data_root / "validated" / delivery_id, write)


def _write_quarantine(data_root: Path, delivery_id: str, out: _Result) -> None:
    def write(folder: Path) -> None:
        for name in {r.entity for r in out.rejections}:
            with (folder / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
                for r in out.rejections:
                    if r.entity == name:
                        handle.write(json.dumps({"delivery_id": delivery_id, "line": r.line,
                                                 "rule": r.rule, "detail": r.detail,
                                                 "record": r.record}) + "\n")  # fmt: skip

    _replace_folder(data_root / "quarantine" / delivery_id, write)


def _load(
    conn: psycopg.Connection,
    delivery: Delivery,
    data_root: Path,
    max_reject_ratio: float,
) -> dict[str, Any]:
    delivery_id = delivery.delivery_id
    for entity in ENTITIES:
        conn.execute(
            f"DELETE FROM staging.{entity.name} WHERE delivery_id = %s".encode(),  # noqa: S608
            (delivery_id,),
        )
    conn.execute("DELETE FROM ops.delivery WHERE delivery_id = %s", (delivery_id,))
    out = _Result()
    files = {f.name: f for f in delivery.files}
    for entity in ENTITIES:
        source = files.get(entity.filename)
        if source is None:
            continue
        before = len(out.rejections)
        total, rows = _parse_file(entity, delivery.path / entity.filename, delivery, out)
        if total != source.rows:
            raise DeliveryError("integrity_error", f"{entity.filename}: row count differs")
        rows = _check_references(conn, entity, rows, out)
        out.accepted[entity.name] = _insert(conn, entity, rows, delivery_id, out)
        out.counts[entity.name] = (source.sha256, total, len(out.rejections) - before)
        out.late += sum(
            r["updated_at"].date() < delivery.business_date for r in out.accepted[entity.name]
        )
    source_rows = sum(c[1] for c in out.counts.values())
    rejected = len(out.rejections)
    _write_quarantine(data_root, delivery_id, out)  # kept even if the delivery fails
    if rejected > source_rows * max_reject_ratio:
        raise DeliveryError(
            "quality_threshold",
            f"{rejected} of {source_rows} rows rejected (limit {max_reject_ratio:.0%})",
        )
    conn.execute(
        "INSERT INTO ops.delivery (delivery_id, business_date, content_sha256, state, source_rows,"
        " accepted_rows, rejected_rows, late_rows, updated_at)"
        # not the column default: that is when the transaction began, before any wait for the lock
        " VALUES (%s, %s, %s, 'loaded', %s, %s, %s, %s, clock_timestamp())",
        (delivery_id, delivery.business_date, delivery.content_sha256, source_rows,
         source_rows - rejected, rejected, out.late),
    )  # fmt: skip
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO ops.delivery_file VALUES (%s, %s, %s, %s, %s, %s)",
            [(delivery_id, name, sha, n, n - bad, bad)
             for name, (sha, n, bad) in out.counts.items()],
        )  # fmt: skip
        cursor.executemany(
            "INSERT INTO ops.rejection VALUES (%s, %s, %s, %s, %s)",
            [(delivery_id, r.entity, r.line, r.rule, r.detail) for r in out.rejections],
        )
    _write_validated(data_root, delivery_id, out)
    return {"source_rows": source_rows, "accepted_rows": source_rows - rejected,
            "rejected_rows": rejected, "late_rows": out.late}  # fmt: skip


def _record_failure(
    conn: psycopg.Connection, delivery_id: str, delivery: Delivery | None, error: DeliveryError
) -> None:
    """Mark the delivery failed, unless an earlier successful load is on record."""
    if delivery is None or error.failure_class == "conflict":
        return
    with conn.transaction():
        conn.execute(
            "INSERT INTO ops.delivery (delivery_id, business_date, content_sha256, state,"
            " failure_class, failure_detail) VALUES (%s, %s, %s, 'failed', %s, %s) "
            "ON CONFLICT (delivery_id) DO UPDATE SET content_sha256 = excluded.content_sha256,"
            " failure_class = excluded.failure_class, failure_detail = excluded.failure_detail,"
            " updated_at = now() WHERE ops.delivery.state = 'failed'",
            (delivery_id, delivery.business_date, delivery.content_sha256,
             error.failure_class, error.detail),
        )  # fmt: skip


def process_delivery(
    settings: DbSettings,
    inbox: Path,
    data_root: Path,
    delivery_id: str,
    *,
    reprocess: bool = False,
    max_reject_ratio: float = MAX_REJECT_RATIO,
) -> dict[str, Any]:
    raw_root = data_root / "raw"
    delivery: Delivery | None = None
    with connect(settings, autocommit=True) as conn:
        run_id = conn.execute(
            "INSERT INTO ops.run (delivery_id) VALUES (%s) RETURNING run_id",
            (delivery_id[:60],),
        ).fetchone()
        assert run_id is not None  # noqa: S101
        summary: dict[str, Any] = {"delivery_id": delivery_id}
        seen: sources.Observation | None = None  # of the inbox folder, not of the raw copy
        try:
            folder = raw_root / delivery_id if reprocess else None
            delivery = read_delivery(inbox, delivery_id, folder=folder)
            seen = None if reprocess else sources.INTACT
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOAD_LOCK,))
                known = conn.execute(
                    "SELECT content_sha256, state FROM ops.delivery WHERE delivery_id = %s",
                    (delivery_id,),
                ).fetchone()
                if known and known[1] == "loaded" and known[0] != delivery.content_sha256:
                    seen = None if reprocess else ("changed", "conflict", "differs from the load")
                    raise DeliveryError(
                        "conflict",
                        "this delivery was loaded with different content; "
                        "send corrections as a new delivery",
                    )
                if known and known[1] == "loaded" and not reprocess:
                    summary["outcome"] = "already_loaded"
                else:
                    if not reprocess:
                        stored = store(delivery, raw_root)
                        delivery = read_delivery(raw_root, delivery_id, folder=stored)
                    summary.update(_load(conn, delivery, data_root, max_reject_ratio))
                    summary["outcome"] = "loaded"
        except (DeliveryError, FileError, OSError, psycopg.Error) as caught:
            if isinstance(caught, DeliveryError):
                error = caught
            elif isinstance(caught, FileError):
                error = DeliveryError("schema_error", str(caught))
            elif isinstance(caught, OSError):
                error = DeliveryError("storage_error", caught.strerror or type(caught).__name__)
            else:
                # The server's message can quote row values, so only its code is kept.
                error = DeliveryError("database_error", f"SQLSTATE {caught.sqlstate or 'none'}")
            _record_failure(conn, delivery_id, delivery, error)
            if delivery is None and not reprocess:  # the inbox folder itself could not be read
                seen = sources.from_error(error)
            summary.update(outcome="failed", failure_class=error.failure_class, detail=error.detail)
        if seen:
            sources.record(conn, delivery_id, seen)
        if summary["outcome"] == "already_loaded":
            # Nothing happened. Keeping a row per delivery per daily run would grow without limit.
            conn.execute("DELETE FROM ops.run WHERE run_id = %s", (run_id[0],))
            return summary
        conn.execute(
            "UPDATE ops.run SET finished_at = clock_timestamp(), outcome = %s, failure_class = %s,"
            " detail = %s WHERE run_id = %s",
            (summary["outcome"], summary.get("failure_class"), summary.get("detail"), run_id[0]),
        )
    return summary


def pending_deliveries(inbox: Path) -> list[str]:
    return sorted(p.name for p in inbox.iterdir() if p.is_dir() and p.name[0] not in "._")


def process_inbox(
    settings: DbSettings, inbox: Path, data_root: Path, *, through: str | None = None
) -> list[dict[str, Any]]:
    """Load deliveries in date order. Later ones depend on earlier ones, so stop at a failure."""
    results = []
    with connect(settings, autocommit=True) as conn:
        if not inbox.is_dir():  # every source is unavailable, and listing it below fails the run
            sources.mark_absent(conn, [])
        pending = pending_deliveries(inbox)
        sources.mark_absent(conn, pending)
    for delivery_id in pending:
        if through and delivery_id[:10] > through:
            continue
        results.append(process_delivery(settings, inbox, data_root, delivery_id))
        if results[-1]["outcome"] == "failed":
            break
    return results
