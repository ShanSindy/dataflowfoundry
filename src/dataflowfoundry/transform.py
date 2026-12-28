"""Build the warehouse, check it, and only then publish it.

Candidates are built in the `warehouse` schema, which the BI role cannot read. dbt runs the data
tests against them and reconciliation compares them with the validated files. Only if both pass are
they moved into `marts`, in one transaction, so a reader sees the previous build or the new one and
a single query never a failed or half-built one. Everything happens under the load lock.

Statements below build identifiers only from the model files in this repository.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

import psycopg

from dataflowfoundry.config import DbSettings, db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.load import LOAD_LOCK
from dataflowfoundry.reconcile import compare, prepare, reconcile

PROJECT = Path(__file__).resolve().parents[2] / "warehouse"
PUBLISHED = "marts"
CANDIDATE = "warehouse"
_KINDS = {"r": "TABLE", "v": "VIEW"}
DBT_TIMEOUT = 1800
# Publication never waits long while holding locks, so readers cannot queue behind it for long and
# it gives way before PostgreSQL's deadlock check (1 s) can pick a reader as the victim.
_LOCK_WAIT = "200ms"
# Autovacuum is cancelled only for someone who has waited past that same check, so it is waited
# out first, under a lock that readers do not notice.
_VACUUM_WAIT = "5s"
_PUBLISH_PATIENCE = 90.0
_RETRY_PAUSE = 0.5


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
        setpriv = shutil.which("setpriv")
        if setpriv:  # dbt must not outlive the process that holds the lock for it
            command = [setpriv, "--pdeathsig", "KILL", "--", *command]
        try:
            done = subprocess.run(  # noqa: S603 - fixed command, no input in arguments
                command, env=env, capture_output=True, text=True, timeout=DBT_TIMEOUT, check=False
            )
        except subprocess.TimeoutExpired:
            raise TransformError(f"dbt did not finish within {DBT_TIMEOUT} s") from None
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
                # Autovacuum would start on the copy at once and publication would then wait to
                # cancel it, about a second a table. The next build replaces the copy anyway.
                conn.execute(
                    f"CREATE TABLE {CANDIDATE}.{name}"
                    " WITH (autovacuum_vacuum_insert_threshold = -1)"
                    f" AS TABLE {PUBLISHED}.{name}".encode()
                )
                conn.execute(f"ANALYZE {CANDIDATE}.{name}".encode())


def _swap(conn: psycopg.Connection, reconciled: bool) -> int:
    """One attempt to replace every published relation with its candidate, all or nothing.

    Records the publication in the same transaction and returns its number.
    """
    with conn.transaction():
        conn.execute(f"SET LOCAL lock_timeout = '{_VACUUM_WAIT}'".encode())
        built, published = _relations(conn, CANDIDATE), _relations(conn, PUBLISHED)
        for schema, relations in ((CANDIDATE, built), (PUBLISHED, published)):
            for name in _published_models():
                if relations.get(name) == "TABLE":
                    conn.execute(
                        f"LOCK TABLE {schema}.{name} IN SHARE UPDATE EXCLUSIVE MODE".encode()
                    )
        conn.execute(f"SET LOCAL lock_timeout = '{_LOCK_WAIT}'".encode())
        for name in _published_models():
            if name not in built:
                raise TransformError(f"no candidate was built for {name}")
            if name in published:
                conn.execute(f"DROP {published[name]} {PUBLISHED}.{name}".encode())
            conn.execute(f"ALTER {built[name]} {CANDIDATE}.{name} SET SCHEMA {PUBLISHED}".encode())
            conn.execute(f"GRANT SELECT ON {PUBLISHED}.{name} TO dff_bi".encode())
        row = conn.execute(
            "INSERT INTO ops.publication (last_load_seq, latest_business_date, reconciled) "
            "SELECT coalesce(max(load_seq), 0), max(business_date), %s FROM ops.delivery "
            "WHERE state = 'loaded' RETURNING publication_id",
            (reconciled,),
        ).fetchone()
        assert row is not None  # noqa: S101 - an aggregate always yields a row
        return int(row[0])


def _publish(conn: psycopg.Connection, reconciled: bool) -> int:
    """Publish when readers allow it. A busy relation releases everything and tries again."""
    deadline = time.monotonic() + _PUBLISH_PATIENCE
    while True:
        try:
            return _swap(conn, reconciled)
        except (psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected):
            if time.monotonic() >= deadline:
                raise  # an OperationalError: the run is retried
            time.sleep(_RETRY_PAUSE)


def _publish_shapes(conn: psycopg.Connection, names: list[str]) -> None:
    """Add missing relations to `marts` without any figures in them."""
    with conn.transaction():
        built = _relations(conn, CANDIDATE)
        for name in names:
            if built[name] == "VIEW":  # the live views over operational history
                conn.execute(f"ALTER VIEW {CANDIDATE}.{name} SET SCHEMA {PUBLISHED}".encode())
            else:
                conn.execute(f"CREATE TABLE {PUBLISHED}.{name} (LIKE {CANDIDATE}.{name})".encode())
            conn.execute(f"GRANT SELECT ON {PUBLISHED}.{name} TO dff_bi".encode())


def _build(
    conn: psycopg.Connection, settings: DbSettings, arguments: list[str]
) -> list[dict[str, Any]]:
    try:
        return _dbt(settings, arguments, CANDIDATE)
    except TransformError:
        conn.execute("SELECT 1")  # a lost database raises here, and that is worth retrying
        raise


def _build_and_check(
    conn: psycopg.Connection,
    settings: DbSettings,
    arguments: list[str],
    data: Path,
    *,
    full_refresh: bool,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build the candidates while recomputing from the files, then hold one against the other.

    The recomputation reads only the delivery list and the files, both settled by the load lock,
    so it starts at once. Nothing is compared until the build is done. If the build fails or is
    interrupted, the recomputation is told to stop, its running statement is cancelled, and it is
    still waited for.
    """
    stop = threading.Event()
    # The pool is left, and so waited for, before the connection its thread uses is closed.
    with connect(settings, autocommit=True) as checker, ThreadPoolExecutor(1) as pool:
        try:
            files = pool.submit(prepare, checker, data, stop.is_set)
            _prepare_candidates(conn, full_refresh=full_refresh)
            results = _build(conn, settings, arguments)
            recomputed = files.result()  # an interrupt while waiting here stops it too
        except BaseException:
            stop.set()
            with suppress(psycopg.Error):  # the failure that brought us here is the one to report
                checker.cancel_safe(timeout=10)
            raise
        return results, compare(checker, recomputed, CANDIDATE)["failed"]


def transform(data: Path | None = None, *, full_refresh: bool = False) -> dict[str, Any]:
    """Build and publish. With `data`, publication also requires the candidates to reconcile."""
    settings = db_settings("transform")
    arguments = ["build", "--full-refresh"] if full_refresh else ["build"]
    failed: list[str] = []
    with _load_lock(settings) as conn:
        if data is None:
            _prepare_candidates(conn, full_refresh=full_refresh)
            results = _build(conn, settings, arguments)
        else:
            results, failed = _build_and_check(
                conn, settings, arguments, data, full_refresh=full_refresh
            )
        publication = None if failed else _publish(conn, data is not None)
    summary = Counter(r["status"] for r in results)
    return {
        "nodes": len(results),
        "results": dict(summary),
        "full_refresh": full_refresh,
        "published": not failed,
        "publication_id": publication,
        "failed": failed,
    }


def check_published(data: Path) -> dict[str, Any]:
    """Reconcile what readers see, with no load or build able to change either side meanwhile."""
    with _load_lock(db_settings("transform")) as conn:
        # The check judges a publication only if nothing has been loaded since it was made.
        current = conn.execute(
            "SELECT publication_id FROM ops.publication WHERE publication_id ="
            " (SELECT max(publication_id) FROM ops.publication) AND last_load_seq >="
            " (SELECT coalesce(max(load_seq), 0) FROM ops.delivery WHERE state = 'loaded')"
        ).fetchone()
        return {**reconcile(data), "publication_id": current[0] if current else None}


def init_warehouse() -> dict[str, list[str]]:
    """Create the models that do not exist yet, so BI setup works before the first load.

    Only `transform` checks figures, so only it may put any in front of a reader. The models are
    built as candidates to learn their columns, and missing tables are published empty, even when
    data has been loaded. Models that already exist are left alone.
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
            _prepare_candidates(conn, full_refresh=True)
            _dbt(settings, ["run"], CANDIDATE)
            _publish_shapes(conn, [name for name in missing if name in _published_models()])
            _prepare_candidates(conn, full_refresh=True)  # drop what was only needed for shape
    return {"created": missing}
