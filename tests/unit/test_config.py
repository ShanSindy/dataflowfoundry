import pytest

from dataflowfoundry.config import ConfigError, db_settings


def test_password_is_read_from_the_role_secret_file(tmp_path):
    (tmp_path / "db_ingest_password").write_text("s3cret-value\n")
    settings = db_settings("ingest", {"DFF_SECRETS_DIR": str(tmp_path)})
    assert (settings.user, settings.password) == ("dff_ingest", "s3cret-value")
    assert (settings.host, settings.port, settings.dbname) == ("db", 5432, "dff")


def test_password_never_appears_in_repr(tmp_path):
    (tmp_path / "db_bi_password").write_text("s3cret-value")
    assert "s3cret-value" not in repr(db_settings("bi", {"DFF_SECRETS_DIR": str(tmp_path)}))


def test_unknown_role_is_rejected_before_any_file_is_read(tmp_path):
    with pytest.raises(ConfigError, match="unknown role"):
        db_settings("../etc", {"DFF_SECRETS_DIR": str(tmp_path)})


@pytest.mark.parametrize("content", [None, "", "  \n"])
def test_missing_or_empty_secret_names_the_file(tmp_path, content):
    if content is not None:
        (tmp_path / "db_ingest_password").write_text(content)
    with pytest.raises(ConfigError, match="db_ingest_password"):
        db_settings("ingest", {"DFF_SECRETS_DIR": str(tmp_path)})
