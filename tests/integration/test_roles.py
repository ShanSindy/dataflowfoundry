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
