from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config
from .exceptions import OrganelleTraceError
from .pipeline import inspect_image, run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="organelle-trace",
        description="Quantify organelle fluorescence in tracked cells",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser("inspect", help="Audit dimensions and metadata")
    inspect_parser.add_argument("image", type=Path)
    inspect_parser.add_argument("--config", required=True, type=Path)

    run_parser = subparsers.add_parser("run", help="Run the complete analysis pipeline")
    run_parser.add_argument("image", type=Path)
    run_parser.add_argument("--config", required=True, type=Path)
    run_parser.add_argument("--output", type=Path, default=None)

    validate_parser = subparsers.add_parser("validate-config", help="Validate analysis YAML")
    validate_parser.add_argument("config", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            print(json.dumps(inspect_image(args.image, args.config), indent=2))
        elif args.command == "run":
            output = run_pipeline(args.image, args.config, args.output)
            print(f"Analysis complete: {output}")
        elif args.command == "validate-config":
            load_config(args.config)
            print(f"Configuration is valid: {args.config}")
        return 0
    except OrganelleTraceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

