"""Command line entry point: `python -m dataflowfoundry <command>`."""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from dataflowfoundry.config import ConfigError, db_settings
from dataflowfoundry.data_dictionary import render
from dataflowfoundry.generator import PROFILES, generate
from dataflowfoundry.load import process_delivery, process_inbox
from dataflowfoundry.migrate import migrate
from dataflowfoundry.reconcile import reconcile
from dataflowfoundry.transform import TransformError, transform


def _generate(args: argparse.Namespace) -> object:
    return generate(args.out, PROFILES[args.profile], args.seed, defects=args.defects)


def _migrate(args: argparse.Namespace) -> object:
    return {"applied": migrate(db_settings("migrator"))}


def _ingest(args: argparse.Namespace) -> object:
    settings = db_settings("ingest")
    if args.delivery:
        results = [
            process_delivery(
                settings, args.inbox, args.data, args.delivery, reprocess=args.reprocess
            )
        ]
    else:
        results = process_inbox(settings, args.inbox, args.data)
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


def _transform(args: argparse.Namespace) -> object:
    return transform(full_refresh=args.full_refresh)


def _reconcile(args: argparse.Namespace) -> object:
    return reconcile(args.data)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dff", description="DataFlowFoundry pipeline")
    commands = parser.add_subparsers(dest="command", required=True)

    gen = commands.add_parser("generate", help="write synthetic source deliveries")
    gen.add_argument("--out", type=Path, required=True, help="new or empty inbox folder")
    gen.add_argument("--profile", choices=sorted(PROFILES), default="small")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--defects", action="store_true", help="add invalid rows with an answer key")
    gen.set_defaults(run=_generate)

    mig = commands.add_parser("migrate", help="apply database migrations")
    mig.set_defaults(run=_migrate)

    ingest = commands.add_parser("ingest", help="store, validate and load deliveries")
    ingest.add_argument("--inbox", type=Path, required=True)
    ingest.add_argument("--data", type=Path, required=True, help="raw, validated, quarantine root")
    ingest.add_argument("--delivery", help="one delivery; default is every one in date order")
    ingest.add_argument(
        "--reprocess", action="store_true", help="rebuild one delivery from its raw copy"
    )
    ingest.set_defaults(run=_ingest)

    build = commands.add_parser("transform", help="build the warehouse and run its data tests")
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
    except TransformError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except (FileExistsError, FileNotFoundError, ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 1 if isinstance(result, dict) and result.get("failed") else 0
