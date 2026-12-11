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

from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.load import LOAD_LOCK

PROJECT = Path(__file__).resolve().parents[2] / "warehouse"


class TransformError(Exception):
    pass


def transform(*, full_refresh: bool = False) -> dict[str, Any]:
    settings = db_settings("transform")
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
        command = [dbt, "build", "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT)]
        if full_refresh:
            command.append("--full-refresh")
        lock.execute("SELECT pg_advisory_lock(%s)", (LOAD_LOCK,))
        done = subprocess.run(  # noqa: S603 - fixed command, no input in arguments
            command, env=env, capture_output=True, text=True, timeout=1800, check=False
        )
        results_path = Path(work) / "target" / "run_results.json"
        results = json.loads(results_path.read_text())["results"] if results_path.exists() else []
    summary = Counter(r["status"] for r in results)
    if done.returncode != 0:
        bad = [
            f"{r['unique_id']} ({(r.get('message') or '')[:300]})"
            for r in results
            if r["status"] in ("error", "fail")
        ]
        detail = "; ".join(bad) or done.stdout[-1500:]
        raise TransformError(f"dbt failed: {detail}")
    return {"nodes": len(results), "results": dict(summary), "full_refresh": full_refresh}
