"""Superset settings. Secrets are read from mounted files."""

from pathlib import Path

from dashboards import COLORS, SCHEME


def _secret(name: str) -> str:
    return Path(f"/run/secrets/{name}").read_text().strip()


SECRET_KEY = _secret("superset_secret_key")
SQLALCHEMY_DATABASE_URI = (
    f"postgresql+psycopg2://superset:{_secret('db_superset_password')}@db:5432/superset"
)
CACHE_CONFIG = {"CACHE_TYPE": "SimpleCache", "CACHE_DEFAULT_TIMEOUT": 60}
DATA_CACHE_CONFIG = CACHE_CONFIG
RATELIMIT_STORAGE_URI = "memory://"
ENABLE_PROXY_FIX = False
PREVENT_UNSAFE_DB_CONNECTIONS = True
FEATURE_FLAGS = {"DASHBOARD_RBAC": False, "EMBEDDED_SUPERSET": False}
APP_NAME = "DataFlowFoundry"

# Restrained teal on slate, light and dark.
THEME_DEFAULT = {
    "token": {"colorPrimary": "#0f766e", "colorLink": "#0f766e", "borderRadius": 2},
    "algorithm": "default",
}
THEME_DARK = {
    "token": {"colorPrimary": "#2dd4bf", "colorLink": "#2dd4bf", "borderRadius": 2},
    "algorithm": "dark",
}

EXTRA_CATEGORICAL_COLOR_SCHEMES = [
    {
        "id": SCHEME,
        "label": "DataFlowFoundry teal",
        "description": "",
        "colors": COLORS,
        "isDefault": True,
    },
]
