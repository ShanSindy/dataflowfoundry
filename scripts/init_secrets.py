"""Create missing local secret files. Existing files are never changed or printed."""

import base64
import os
import secrets
from pathlib import Path

NAMES = (
    "db_admin_password",
    "db_migrator_password",
    "db_ingest_password",
    "db_transform_password",
    "db_bi_password",
    "db_airflow_password",
    "db_superset_password",
    "airflow_admin_password",
    "airflow_jwt_secret",
    "airflow_fernet_key",
    "superset_admin_password",
    "superset_secret_key",
)


def main() -> None:
    directory = Path(__file__).resolve().parent.parent / "secrets"
    directory.mkdir(exist_ok=True)
    for name in NAMES:
        path = directory / name
        if path.exists():
            print(f"kept    {name}")
            continue
        if name == "airflow_fernet_key":  # Fernet needs exactly 32 bytes, base64 encoded
            path.write_bytes(base64.urlsafe_b64encode(os.urandom(32)))
        else:
            path.write_bytes(secrets.token_urlsafe(32).encode())
        print(f"created {name}")


if __name__ == "__main__":
    main()
