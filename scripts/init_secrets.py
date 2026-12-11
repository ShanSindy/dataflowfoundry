"""Create missing local secret files. Existing files are never changed or printed."""

import secrets
from pathlib import Path

NAMES = (
    "db_admin_password",
    "db_migrator_password",
    "db_ingest_password",
    "db_transform_password",
    "db_bi_password",
)


def main() -> None:
    directory = Path(__file__).resolve().parent.parent / "secrets"
    directory.mkdir(exist_ok=True)
    for name in NAMES:
        path = directory / name
        if path.exists():
            print(f"kept    {name}")
            continue
        path.write_bytes(secrets.token_urlsafe(32).encode())
        print(f"created {name}")


if __name__ == "__main__":
    main()
