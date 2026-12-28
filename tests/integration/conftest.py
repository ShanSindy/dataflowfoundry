import pytest

from dataflowfoundry.config import db_settings
from dataflowfoundry.contracts import ENTITIES
from dataflowfoundry.db import connect
from dataflowfoundry.migrate import migrate


@pytest.fixture(scope="session")
def migrated():
    migrate(db_settings("migrator"))


@pytest.fixture
def clean_db(migrated):
    """Empty the pipeline tables. Only ever runs against the disposable test server."""
    settings = db_settings("migrator")
    assert settings.host == "testdb", "integration tests refuse to run outside the test server"
    tables = [f"staging.{e.name}" for e in ENTITIES]
    tables += [
        "ops.rejection",
        "ops.delivery_file",
        "ops.delivery",
        "ops.run",
        "ops.step",
        "ops.publication",
        "ops.source_state",
    ]
    with connect(settings) as conn:
        conn.execute(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY")
