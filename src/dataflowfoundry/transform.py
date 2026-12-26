"""Build the warehouse, check it, and only then publish it.

Candidates are built in the `warehouse` schema, which the BI role cannot read. dbt runs the data
tests against them and reconciliation compares them with the validated files. Only if both pass are
they moved into `marts`, in one transaction, so a reader sees the previous build or the new one and
never a failed or half-built one. Everything happens under the load lock.

Statements below build identifiers only from the model files in this repository.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg

from dataflowfoundry.config import DbSettings, db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.load import LOAD_LOCK
from dataflowfoundry.reconcile import reconcile

PROJECT = Path(__file__).resolve().parents[2] / "warehouse"
PUBLISHED = "marts"
CANDIDATE = "warehouse"
_KINDS = {"r": "TABLE", "v": "VIEW"}


class TransformError(Exception):
    pass


def _published_models() -> dict[str, bool]:
    """Every model that BI reads, and whether it builds incrementally."""
    return {
        path.stem: "materialized='incremental'" in path.read_text(encoding="utf-8")
        for folder in ("core", "marts")
        for path in sorted((PROJECT / "models" / folder).glob("*.sql"))
    }


@contextmanager
def _load_lock(settings: DbSettings) -> Iterator[psycopg.Connection]:
    """Hold off loads and other builds, so inputs cannot change between build and publication."""
    with connect(settings, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (LOAD_LOCK,))
        yield conn


def _dbt(settings: DbSettings, arguments: list[str], marts_schema: str) -> list[dict[str, Any]]:
    """Run one dbt command and return its node results. The caller holds the load lock."""
    beside = Path(sys.executable).with_name("dbt")  # the same virtualenv as this process
    dbt = str(beside) if beside.exists() else shutil.which("dbt")
    if dbt is None:
        raise TransformError("dbt is not installed")
    with tempfile.TemporaryDirectory() as work:
        env = dict(
            os.environ,
            DFF_DB_HOST=settings.host,
            DFF_DB_PORT=str(settings.port),
            DFF_DB_NAME=settings.dbname,
            DFF_MARTS_SCHEMA=marts_schema,
            DBT_ENV_SECRET_DB_PASSWORD=settings.password,
            DBT_SEND_ANONYMOUS_USAGE_STATS="false",
            DBT_TARGET_PATH=f"{work}/target",
            DBT_LOG_PATH=f"{work}/logs",
        )
        command = [dbt, *arguments, "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT)]
        done = subprocess.run(  # noqa: S603 - fixed command, no input in arguments
            command, env=env, capture_output=True, text=True, timeout=1800, check=False
        )
        results_path = Path(work) / "target" / "run_results.json"
        results = json.loads(results_path.read_text())["results"] if results_path.exists() else []
    if done.returncode != 0:
        bad = [
            f"{r['unique_id']} ({(r.get('message') or '')[:300]})"
            for r in results
            if r["status"] in ("error", "fail")
        ]
        detail = "; ".join(bad) or done.stdout[-1500:]
        raise TransformError(f"dbt failed: {detail}")
    return results


def _relations(conn: psycopg.Connection, schema: str) -> dict[str, str]:
    """Tables and views in a schema, by name, as the keyword that drops or alters them."""
    rows = conn.execute(
        "SELECT c.relname, c.relkind::text FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relkind IN ('r', 'v')",
        (schema,),
    )
    return {name: _KINDS[kind] for name, kind in rows}


def _prepare_candidates(conn: psycopg.Connection, *, full_refresh: bool) -> None:
    """Clear what an earlier build left, then give incremental models the published rows."""
    models = _published_models()
    with conn.transaction():
        left, published = _relations(conn, CANDIDATE), _relations(conn, PUBLISHED)
        for name, incremental in models.items():
            if name in left:
                conn.execute(f"DROP {left[name]} {CANDIDATE}.{name} CASCADE".encode())
            if incremental and not full_refresh and name in published:
                conn.execute(
                    f"CREATE TABLE {CANDIDATE}.{name} AS TABLE {PUBLISHED}.{name}".encode()
                )
                conn.execute(f"ANALYZE {CANDIDATE}.{name}".encode())


def _publish(conn: psycopg.Connection) -> None:
    """Replace every published relation with its candidate, all or nothing."""
    with conn.transaction():
        # A long dashboard query delays publication; give up rather than queue readers forever.
        conn.execute("SET LOCAL lock_timeout = '90s'")
        built, published = _relations(conn, CANDIDATE), _relations(conn, PUBLISHED)
        for name in _published_models():
            if name not in built:
                raise TransformError(f"no candidate was built for {name}")
            if name in published:
                conn.execute(f"DROP {published[name]} {PUBLISHED}.{name}".encode())
            conn.execute(f"ALTER {built[name]} {CANDIDATE}.{name} SET SCHEMA {PUBLISHED}".encode())
            conn.execute(f"GRANT SELECT ON {PUBLISHED}.{name} TO dff_bi".encode())


def transform(data: Path | None = None, *, full_refresh: bool = False) -> dict[str, Any]:
    """Build and publish. With `data`, publication also requires the candidates to reconcile."""
    settings = db_settings("transform")
    arguments = ["build", "--full-refresh"] if full_refresh else ["build"]
    failed: list[str] = []
    with _load_lock(settings) as conn:
        _prepare_candidates(conn, full_refresh=full_refresh)
        results = _dbt(settings, arguments, CANDIDATE)
        if data is not None:
            failed = reconcile(data, schema=CANDIDATE)["failed"]
        if not failed:
            _publish(conn)
    summary = Counter(r["status"] for r in results)
    return {
        "nodes": len(results),
        "results": dict(summary),
        "full_refresh": full_refresh,
        "published": not failed,
        "failed": failed,
    }


def init_warehouse() -> dict[str, list[str]]:
    """Build the models that do not exist yet, so BI setup works before the first load.

    On a new deployment staging is empty, so the new tables are empty. Models that already
    exist are not selected, so a loaded warehouse is left alone.
    """
    settings = db_settings("transform")
    with _load_lock(settings) as conn:
        existing = {CANDIDATE: _relations(conn, CANDIDATE), PUBLISHED: _relations(conn, PUBLISHED)}
        missing = sorted(
            path.stem
            for path in (PROJECT / "models").rglob("*.sql")
            if path.stem not in existing[CANDIDATE if path.parent.name == "staging" else PUBLISHED]
        )
        if missing:
            _dbt(settings, ["run", "--select", *missing], PUBLISHED)
    return {"created": missing}
