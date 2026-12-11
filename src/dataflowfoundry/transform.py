"""Run dbt (models and data tests) under the load lock, so inputs cannot change mid-build."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from dataflowfoundry.config import DbSettings, db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.load import LOAD_LOCK

PROJECT = Path(__file__).resolve().parents[2] / "warehouse"


class TransformError(Exception):
    pass


def _dbt(settings: DbSettings, arguments: list[str]) -> list[dict[str, Any]]:
    """Run one dbt command under the load lock and return its node results."""
    beside = Path(sys.executable).with_name("dbt")  # the same virtualenv as this process
    dbt = str(beside) if beside.exists() else shutil.which("dbt")
    if dbt is None:
        raise TransformError("dbt is not installed")
    with tempfile.TemporaryDirectory() as work, connect(settings, autocommit=True) as lock:
        env = dict(
            os.environ,
            DFF_DB_HOST=settings.host,
            DFF_DB_PORT=str(settings.port),
            DFF_DB_NAME=settings.dbname,
            DBT_ENV_SECRET_DB_PASSWORD=settings.password,
            DBT_SEND_ANONYMOUS_USAGE_STATS="false",
            DBT_TARGET_PATH=f"{work}/target",
            DBT_LOG_PATH=f"{work}/logs",
        )
        command = [dbt, *arguments, "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT)]
        lock.execute("SELECT pg_advisory_lock(%s)", (LOAD_LOCK,))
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


def transform(*, full_refresh: bool = False) -> dict[str, Any]:
    arguments = ["build", "--full-refresh"] if full_refresh else ["build"]
    results = _dbt(db_settings("transform"), arguments)
    summary = Counter(r["status"] for r in results)
    return {"nodes": len(results), "results": dict(summary), "full_refresh": full_refresh}


def init_warehouse() -> dict[str, list[str]]:
    """Build the models that do not exist yet, so BI setup works before the first load.

    On a new deployment staging is empty, so the new tables are empty. Models that already
    exist are not selected, so a loaded warehouse is left alone.
    """
    settings = db_settings("transform")
    with connect(settings) as conn:
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname IN ('marts', 'warehouse') AND c.relkind IN ('r', 'v')"
            )
        }
    models = {path.stem for path in (PROJECT / "models").rglob("*.sql")}
    missing = sorted(models - existing)
    if missing:
        _dbt(settings, ["run", "--select", *missing])
    return {"created": missing}
