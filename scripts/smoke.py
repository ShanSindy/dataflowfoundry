"""Start from empty volumes and push a tiny dataset through the real images. CI runs this.

    python scripts/smoke.py

Uses the disposable project dataflowfoundry-smoke and deletes its volumes before and after. It
publishes ports 8188 and 8189, so stop a running deployment first. It covers what unit and
integration tests cannot: Compose start order, image contents, Superset setup and the DAG. It does
not render dashboards in a browser or start the Airflow web server and scheduler.
"""

import json
import sys
import urllib.request

from stack import ROOT, Stack

sys.path.insert(0, str(ROOT / "bi"))
from dashboards import DASHBOARDS, chart_sql

stack = Stack("dataflowfoundry-smoke")
EVERYTHING = ("--profile", "bi", "--profile", "orchestration", "--profile", "tools")
LOAD = ("ingest", "--inbox", "/data/inbox", "--data", "/data/lake")


def expect(ok: bool, name: str, observed: object = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name} {observed}".rstrip(), flush=True)
    if not ok:
        raise SystemExit(f"smoke test failed: {name}")


def pipeline(*args: str) -> dict:
    done = stack.pipeline(*args)
    output = done.stdout.decode(errors="replace").strip()
    expect(done.returncode == 0, f"pipeline {args[0]}", "" if done.returncode == 0 else output)
    return json.loads(output.splitlines()[-1])


def superset(path: str, token: str | None = None, body: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    url = f"http://127.0.0.1:8188/api/v1/{path}"
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - loopback
        return json.load(response)


def check_dashboards_exist() -> None:
    password = (ROOT / "secrets" / "superset_admin_password").read_text().strip()
    login = {"username": "admin", "password": password, "provider": "db"}
    token = superset("security/login", body=login)["access_token"]
    for dashboard in DASHBOARDS:
        charts = superset(f"dashboard/{dashboard['slug']}/charts", token)["result"]
        expect(
            len(charts) == len(dashboard["charts"]),
            f"dashboard {dashboard['slug']} is provisioned",
            f"({len(charts)} charts)",
        )


def run_the_dag() -> None:
    airflow = ("--profile", "orchestration", "run", "--rm", "-T", "airflow-init")
    stack.compose(*airflow)  # its own command: migrate Airflow's database
    stack.compose(*airflow, "dags", "test", "dff_pipeline")


def check_charts_have_data() -> None:
    empty = [
        f"{dashboard['slug']}: {chart['name']}"
        for dashboard in DASHBOARDS
        for chart in dashboard["charts"]
        if not stack.query(f"SET ROLE dff_bi;\n{chart_sql(chart)};")
    ]
    expect(not empty, "every chart query returns data to the BI role", empty or "")


def smoke() -> None:
    stack.compose(*EVERYTHING, "down", "-v", "--remove-orphans")
    stack.compose(*EVERYTHING, "build")  # `up --build` would leave the other images stale
    stack.compose("--profile", "bi", "up", "-d", "--wait")
    expect(True, "database, warehouse and Superset start from empty volumes")
    check_dashboards_exist()

    pipeline("generate", "--profile", "fixture", "--seed", "9", "--defects", "--out", "/data/inbox")
    days = sorted(d for d in stack.tool("ls", "/data/inbox").decode().split() if d[:1].isdigit())
    pipeline(*LOAD, "--through", days[-3])
    pipeline("transform", "--data", "/data/lake")

    run_the_dag()
    facts = stack.facts()
    expect(
        facts["loaded_deliveries"] == str(len(days)),
        "the DAG loads the remaining deliveries",
        f"({facts['loaded_deliveries']} of {len(days)})",
    )
    recorded = stack.query("select count(*) from ops.step")
    shown = stack.query("select count(*) from marts.mart_data_steps")
    expect(recorded == shown == "3", "build history is current", f"({shown} of {recorded} shown)")
    check_charts_have_data()

    again = pipeline(*LOAD)
    expect(again["loaded"] == 0, "loading again loads nothing")
    pipeline("transform", "--data", "/data/lake")
    expect(stack.facts() == facts, "and changes no total")
    reconciled = pipeline("reconcile", "--data", "/data/lake")
    expect(not reconciled["failed"], "totals reconcile with the validated files")


def main() -> None:
    try:
        smoke()
    except BaseException:
        print(stack.run(*EVERYTHING, "logs", "--tail", "60").stdout.decode(errors="replace"))
        raise
    finally:
        stack.run(*EVERYTHING, "down", "-v", "--remove-orphans")
    print("smoke test passed")


if __name__ == "__main__":
    main()
