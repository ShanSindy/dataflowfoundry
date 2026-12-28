"""Command line entry point: `python -m dataflowfoundry <command>`."""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from dataflowfoundry import sources
from dataflowfoundry.config import ConfigError, db_settings
from dataflowfoundry.contracts import CONTRACT_VERSION, SUPPORTED_VERSIONS
from dataflowfoundry.data_dictionary import render
from dataflowfoundry.db import connect
from dataflowfoundry.generator import PROFILES, generate
from dataflowfoundry.load import pending_deliveries, process_delivery, process_inbox
from dataflowfoundry.migrate import migrate
from dataflowfoundry.transform import TransformError, check_published, init_warehouse, transform

TEMPORARY = 75  # EX_TEMPFAIL: worth retrying


def _check_source(args: argparse.Namespace) -> object:
    try:
        with connect(db_settings("ingest"), autocommit=True) as conn:
            if not args.inbox.is_dir():  # recorded before the listing below fails
                sources.mark_absent(conn, [])
            names = pending_deliveries(args.inbox)
            failed = sources.sweep(conn, args.inbox, names)
    except (psycopg.Error, ConfigError):  # the check itself needs no database
        print("warning: source state could not be recorded", file=sys.stderr)
        names = pending_deliveries(args.inbox)
        found = [(name, sources.examine(args.inbox, name)) for name in names]
        failed = [
            {"delivery_id": name, "failure_class": kind, "detail": detail}
            for name, (state, kind, detail) in found
            if state != "intact"
        ]
    return {"deliveries": len(names), "failed": failed}


def _generate(args: argparse.Namespace) -> object:
    return generate(
        args.out,
        PROFILES[args.profile],
        args.seed,
        defects=args.defects,
        contract=args.contract,
    )


def _migrate(args: argparse.Namespace) -> object:
    return {"applied": migrate(db_settings("migrator"))}


def _ingest(args: argparse.Namespace) -> object:
    settings = db_settings("ingest")
    if args.delivery:
        name = args.delivery.rstrip("/\\")  # as a shell completes a folder name
        if name in ("", ".", "..") or "/" in name or "\\" in name:  # nothing is recorded under a path
            raise ConfigError("--delivery takes a folder name, not a path")
        results = [
            process_delivery(settings, args.inbox, args.data, name, reprocess=args.reprocess)
        ]
    else:
        results = process_inbox(settings, args.inbox, args.data, through=args.through)
    failed = [r for r in results if r["outcome"] == "failed"]
    totals = {
        key: sum(r.get(key, 0) for r in results)
        for key in ("source_rows", "accepted_rows", "rejected_rows", "late_rows")
    }
    return {
        "deliveries": len(results),
        "loaded": sum(r["outcome"] == "loaded" for r in results),
        "already_loaded": sum(r["outcome"] == "already_loaded" for r in results),
        **totals,
        "failed": failed,
    }


def _record_step(
    step: str,
    started: datetime,
    outcome: str,
    detail: str | None,
    result: str,
    publication: int | None,
) -> None:
    try:
        with connect(db_settings("ingest")) as conn:
            conn.execute(
                "INSERT INTO ops.step (step, started_at, outcome, detail, result, publication_id)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (step, started, outcome, detail, result, publication),
            )
    except psycopg.Error:
        print("warning: step history could not be recorded", file=sys.stderr)


def _recorded(step: str, action: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Keep a history of builds and reconciliations for the data operations dashboard."""
    started = datetime.now(UTC)
    outcome, detail, publication = "failed", None, None
    conclusion = "build error" if step == "transform" else "check error"
    try:
        result = action()
        failed = result.get("failed")
        outcome = "failed" if failed else "ok"
        detail = ", ".join(failed or []) or None
        publication = result.get("publication_id")
        if step == "transform":
            conclusion = "held back" if failed else "published"
        else:
            conclusion = "failed" if failed else "passed"
        return result
    except TransformError as error:
        detail = str(error)[:500]
        raise
    finally:
        _record_step(step, started, outcome, detail, conclusion, publication)


def _transform(args: argparse.Namespace) -> object:
    return _recorded("transform", lambda: transform(args.data, full_refresh=args.full_refresh))


def _init_warehouse(args: argparse.Namespace) -> object:
    return init_warehouse()


def _reconcile(args: argparse.Namespace) -> object:
    return _recorded("reconcile", lambda: check_published(args.data))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dff", description="DataFlowFoundry pipeline")
    commands = parser.add_subparsers(dest="command", required=True)

    gen = commands.add_parser("generate", help="write synthetic source deliveries")
    gen.add_argument("--out", type=Path, required=True, help="new or empty inbox folder")
    gen.add_argument("--profile", choices=sorted(PROFILES), default="small")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--defects", action="store_true", help="add invalid rows with an answer key")
    gen.add_argument(
        "--contract",
        type=int,
        choices=SUPPORTED_VERSIONS,
        default=CONTRACT_VERSION,
        help="source contract version; 1 has no procurement",
    )
    gen.set_defaults(run=_generate)

    source = commands.add_parser("check-source", help="verify every delivery against its manifest")
    source.add_argument("--inbox", type=Path, required=True)
    source.set_defaults(run=_check_source)

    mig = commands.add_parser("migrate", help="apply database migrations")
    mig.set_defaults(run=_migrate)

    ingest = commands.add_parser("ingest", help="store, validate and load deliveries")
    ingest.add_argument("--inbox", type=Path, required=True)
    ingest.add_argument("--data", type=Path, required=True, help="raw, validated, quarantine root")
    ingest.add_argument("--delivery", help="one delivery; default is every one in date order")
    ingest.add_argument("--through", help="ignore deliveries dated after this YYYY-MM-DD")
    ingest.add_argument(
        "--reprocess", action="store_true", help="rebuild one delivery from its raw copy"
    )
    ingest.set_defaults(run=_ingest)

    init = commands.add_parser("init-warehouse", help="create warehouse tables that are missing")
    init.set_defaults(run=_init_warehouse)

    build = commands.add_parser("transform", help="build the warehouse, check it and publish it")
    build.add_argument("--data", type=Path, required=True, help="validated files to reconcile with")
    build.add_argument("--full-refresh", action="store_true")
    build.set_defaults(run=_transform)

    check = commands.add_parser("reconcile", help="compare warehouse totals with validated files")
    check.add_argument("--data", type=Path, required=True)
    check.set_defaults(run=_reconcile)

    dictionary = commands.add_parser("data-dictionary", help="print the source data dictionary")
    dictionary.set_defaults(run=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "data-dictionary":
        sys.stdout.write(render())
        return 0
    try:
        result = args.run(args)
    except psycopg.OperationalError as error:
        print(f"error: temporary database problem ({type(error).__name__})", file=sys.stderr)
        return TEMPORARY
    except TransformError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except (OSError, ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    failed = result.get("failed") if isinstance(result, dict) else None
    if not failed:
        return 0
    transient = all(
        isinstance(f, dict) and f.get("failure_class") == "database_error" for f in failed
    )
    return TEMPORARY if transient else 1
