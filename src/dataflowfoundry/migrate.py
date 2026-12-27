"""Apply the SQL files in migrations/ once each, in name order, as the migrator role."""

from pathlib import Path

from dataflowfoundry.config import DbSettings
from dataflowfoundry.contracts import ENTITIES
from dataflowfoundry.db import connect
from dataflowfoundry.validation import column_name

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
_TYPES = {"int": "integer", "money": "bigint", "date": "date", "timestamp": "timestamptz"}


def staging_ddl(since: int = 1) -> str:
    """Staging tables for the entities new in one contract version (committed as a migration)."""
    out = ["-- Generated from contracts.py (staging_ddl). One row per delivered record version.\n"]
    added = [entity for entity in ENTITIES if entity.since == since]
    for entity in added:
        lines = []
        for field in entity.fields:
            null = "" if field.nullable else " NOT NULL"
            lines.append(f"    {column_name(field)} {_TYPES.get(field.type, 'text')}{null},")
        key = ", ".join((*entity.key, "updated_at"))
        out.append(
            f"CREATE TABLE staging.{entity.name} (\n" + "\n".join(lines) + "\n"
            "    delivery_id text NOT NULL,\n"
            "    source_line integer NOT NULL,\n"
            f"    PRIMARY KEY ({key})\n"
            ");\n"
            f"CREATE INDEX ON staging.{entity.name} (delivery_id);\n"
        )
    tables = "ALL TABLES IN SCHEMA staging"
    if since > 1:
        tables = ", ".join(f"staging.{entity.name}" for entity in added)
    out.append(
        f"GRANT SELECT, INSERT, DELETE ON {tables} TO dff_ingest;\n"
        f"GRANT SELECT ON {tables} TO dff_transform;\n"
    )
    return "\n".join(out)


def migrate(settings: DbSettings, directory: Path = MIGRATIONS) -> list[str]:
    applied = []
    with connect(settings, autocommit=True) as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(727000)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ops.schema_migration "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row[0] for row in conn.execute("SELECT name FROM ops.schema_migration")}
        for path in sorted(directory.glob("*.sql")):
            if path.name in done:
                continue
            conn.execute(path.read_text(encoding="utf-8").encode())
            conn.execute("INSERT INTO ops.schema_migration (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied
