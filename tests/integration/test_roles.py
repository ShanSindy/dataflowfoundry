"""Least privilege, proven against a real server with the real role passwords."""

from pathlib import Path

import psycopg
import pytest

from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("role", ["migrator", "ingest", "transform", "bi"])
def test_no_application_role_is_powerful(role):
    with connect(db_settings(role)) as conn:
        row = conn.execute(
            "SELECT rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
    assert row == (False, False, False)


@pytest.mark.parametrize(
    ("role", "statement"),
    [
        ("bi", "CREATE TABLE marts.intruder (x int)"),
        ("bi", "SELECT * FROM staging.nothing"),
        ("ingest", "CREATE TABLE marts.intruder (x int)"),
        ("ingest", "CREATE TABLE public.intruder (x int)"),
        ("transform", "CREATE TABLE staging.intruder (x int)"),
        ("bi", "CREATE TEMP TABLE intruder (x int)"),
    ],
)
def test_role_cannot_act_outside_its_responsibility(role, statement):
    with connect(db_settings(role)) as conn, pytest.raises(psycopg.Error) as error:
        conn.execute(statement)
    assert error.value.sqlstate in {"42501", "25006"}  # insufficient privilege / read only


def test_wrong_password_is_refused():
    settings = db_settings("bi")
    wrong = type(settings)(settings.host, settings.port, settings.dbname, settings.user, "wrong")
    with pytest.raises(psycopg.OperationalError):
        connect(wrong)


@pytest.mark.parametrize("service", ["airflow", "superset"])
def test_tool_accounts_cannot_open_the_warehouse_database(service):
    base = db_settings("bi")
    password = (Path("/run/secrets") / f"db_{service}_password").read_text().strip()
    outsider = type(base)(base.host, base.port, "dff", service, password)
    with pytest.raises(psycopg.OperationalError, match="permission denied for database"):
        connect(outsider)


SERVICE_ACCOUNTS = ["migrator", "ingest", "transform", "bi", "airflow", "superset"]


def account(name, dbname):
    base = db_settings("bi")
    user = name if name in {"airflow", "superset"} else f"dff_{name}"
    password = (Path("/run/secrets") / f"db_{name}_password").read_text().strip()
    return type(base)(base.host, base.port, dbname, user, password)


@pytest.mark.parametrize(
    ("name", "dbname"),
    [(n, d) for n in SERVICE_ACCOUNTS for d in ("postgres", "airflow", "superset") if n != d],
)
def test_service_accounts_open_only_their_own_database(name, dbname):
    with pytest.raises(psycopg.OperationalError, match="permission denied for database"):
        connect(account(name, dbname))


def test_a_dashboard_query_cannot_monopolise_the_server():
    """The BI login is the one that runs queries a person types."""
    with connect(db_settings("bi")) as conn:
        limits = conn.execute(
            "SELECT rolconnlimit, current_setting('statement_timeout'),"
            " current_setting('temp_file_limit') FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
    assert limits == (20, "1min", "1GB")


def test_jit_is_off_because_compiling_cost_more_than_running():
    """The warehouse queries are short; see docs/performance.md for the measurement."""
    with connect(db_settings("transform")) as conn:
        assert conn.execute("SHOW jit").fetchone() == ("off",)
