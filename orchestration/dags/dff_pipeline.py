"""The daily batch: verify sources, load, transform, reconcile.

Each task runs one `dataflowfoundry` command in the pipeline's own virtualenv. Retries are only for
temporary failures; bad data fails at once. One run at a time, and the commands lock the database.
"""

import os
import subprocess
from datetime import datetime, timedelta

from airflow.exceptions import AirflowException, AirflowFailException
from airflow.sdk import Param, dag, task
from dff_steps import classify

INBOX = "/data/inbox"
LAKE = "/data/lake"


def run_step(*arguments: str) -> None:
    environment = {
        "PATH": "/opt/dff-venv/bin:/usr/bin:/bin",
        "PYTHONPATH": "/opt/dff/src",
        "DFF_DB_HOST": os.environ.get("DFF_DB_HOST", "db"),
    }
    done = subprocess.run(  # noqa: S603 - argument list, no shell
        ["/opt/dff-venv/bin/python", "-m", "dataflowfoundry", *arguments],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    print(done.stdout[-8000:])
    print(done.stderr[-8000:])
    verdict = classify(done.returncode)
    message = f"{arguments[0]} exited {done.returncode}"
    if verdict == "retry":
        raise AirflowException(message)
    if verdict == "fail":
        raise AirflowFailException(message)  # retrying cannot fix this


@dag(
    dag_id="dff_pipeline",
    schedule="@daily",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,
    params={
        "through": Param("", type="string", pattern=r"^(\d{4}-\d{2}-\d{2})?$"),
        "full_refresh": Param(False, type="boolean"),
    },
    default_args={
        "retries": 3,
        "retry_delay": timedelta(seconds=30),
        "retry_exponential_backoff": True,
        "execution_timeout": timedelta(minutes=30),
    },
)
def pipeline() -> None:
    @task
    def check_source() -> None:
        run_step("check-source", "--inbox", INBOX)

    @task
    def ingest(params: dict) -> None:
        through = ["--through", params["through"]] if params["through"] else []
        run_step("ingest", "--inbox", INBOX, "--data", LAKE, *through)

    @task
    def transform(params: dict) -> None:
        full = ["--full-refresh"] if params["full_refresh"] else []
        run_step("transform", "--data", LAKE, *full)

    @task
    def reconcile() -> None:
        run_step("reconcile", "--data", LAKE)

    check_source() >> ingest() >> transform() >> reconcile()


pipeline()
