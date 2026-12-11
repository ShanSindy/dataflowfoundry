"""Back up or restore the warehouse database and the data volume. Run on the host:

    python scripts/backup.py create  --out ../backups/2026-12-10
    python scripts/backup.py restore --from ../backups/2026-12-10 --project dataflowfoundry-restore

The database is dumped first and the files copied second. Raw files are only ever added, so the copy
holds everything the dump refers to. Secrets are not included: a restore uses the secrets present on
the machine. Airflow history and Superset state are not included; dashboards are rebuilt from code.
"""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from stack import Stack

DUMP, DATA, MANIFEST = "warehouse.dump", "data.tar", "backup.json"


def sha256_of(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def create(stack: Stack, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    facts = stack.facts()
    dump = stack.compose(
        "exec", "-T", "db", "sh", "-c", 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'
    )
    (out / DUMP).write_bytes(dump)
    (out / DATA).write_bytes(stack.tool("tar", "-C", "/data", "-cf", "-", "."))
    if stack.facts() != facts:
        raise SystemExit("data changed while the backup ran; take it again when no load is running")
    manifest = {
        "taken_at": time.strftime("%Y-%m-%d %H:%M"),
        "seconds": round(time.perf_counter() - started, 1),
        "files": {
            n: {"sha256": sha256_of(out / n), "bytes": (out / n).stat().st_size}
            for n in (DUMP, DATA)
        },
        "facts": facts,
    }
    (out / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


def restore(stack: Stack, source: Path) -> None:
    manifest = json.loads((source / MANIFEST).read_text(encoding="utf-8"))
    for name, expected in manifest["files"].items():
        if sha256_of(source / name) != expected["sha256"]:
            raise SystemExit(f"{name} does not match its checksum; nothing was restored")
    started = time.perf_counter()
    stack.compose("up", "-d", "--wait", "db")
    exists = stack.query("select to_regclass('ops.delivery') is not null")
    if exists == "t" and stack.query("select count(*) from ops.delivery") != "0":
        raise SystemExit(f"{stack.project} already holds data; restore only into an empty one")
    restore_command = (
        'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --exit-on-error'
    )
    stack.compose(
        "exec", "-T", "db", "sh", "-c", restore_command, stdin=(source / DUMP).read_bytes()
    )
    stack.tool("tar", "-C", "/data", "-xf", "-", stdin=(source / DATA).read_bytes())
    facts = stack.facts()
    if facts != manifest["facts"]:
        raise SystemExit(f"restored values differ: {facts} != {manifest['facts']}")
    reconciled = stack.pipeline("reconcile", "--data", "/data/lake")
    if reconciled.returncode:
        raise SystemExit("restored database and files do not reconcile")
    print(
        json.dumps(
            {
                "restored_into": stack.project,
                "seconds": round(time.perf_counter() - started, 1),
                "facts_match": True,
                "reconciliation": json.loads(reconciled.stdout.decode().strip().splitlines()[-1]),
            },
            indent=2,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create")
    make.add_argument("--out", type=Path, required=True)
    make.add_argument("--project", default="dataflowfoundry")
    back = commands.add_parser("restore")
    back.add_argument("--from", dest="source", type=Path, required=True)
    back.add_argument("--project", required=True)
    args = parser.parse_args()
    if args.command == "create":
        create(Stack(args.project), args.out)
    else:
        restore(Stack(args.project), args.source)


if __name__ == "__main__":
    sys.exit(main())
