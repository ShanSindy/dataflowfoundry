"""Command line entry point: `python -m dataflowfoundry <command>`."""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from dataflowfoundry.data_dictionary import render
from dataflowfoundry.generator import PROFILES, generate


def _generate(args: argparse.Namespace) -> object:
    return generate(args.out, PROFILES[args.profile], args.seed, defects=args.defects)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dff", description="DataFlowFoundry pipeline")
    commands = parser.add_subparsers(dest="command", required=True)

    gen = commands.add_parser("generate", help="write synthetic source deliveries")
    gen.add_argument("--out", type=Path, required=True, help="new or empty inbox folder")
    gen.add_argument("--profile", choices=sorted(PROFILES), default="small")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--defects", action="store_true", help="add invalid rows with an answer key")
    gen.set_defaults(run=_generate)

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
    except (FileExistsError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0
