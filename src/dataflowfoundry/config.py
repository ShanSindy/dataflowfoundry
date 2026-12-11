"""Database settings. Passwords come from secret files, never from the command line."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

ROLES = frozenset({"admin", "migrator", "ingest", "transform", "bi"})


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    dbname: str
    user: str
    password: str = field(repr=False)


def db_settings(role: str, env: Mapping[str, str] | None = None) -> DbSettings:
    env = os.environ if env is None else env
    if role not in ROLES:
        raise ConfigError(f"unknown role: {role!r}")
    secret = Path(env.get("DFF_SECRETS_DIR", "/run/secrets")) / f"db_{role}_password"
    try:
        password = secret.read_text(encoding="utf-8").strip()
    except OSError:
        raise ConfigError(f"cannot read secret file {secret.name}") from None
    if not password:
        raise ConfigError(f"secret file {secret.name} is empty")
    return DbSettings(
        host=env.get("DFF_DB_HOST", "db"),
        port=int(env.get("DFF_DB_PORT", "5432")),
        dbname=env.get("DFF_DB_NAME", "dff"),
        user=f"dff_{role}",
        password=password,
    )
