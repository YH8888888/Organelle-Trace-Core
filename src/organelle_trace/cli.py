from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config
from .exceptions import OrganelleTraceError
from .model_manager import (
    TextProgress,
    backend_dependency_error,
    catalog_names,
    ensure_model,
    format_bytes,
    list_models,
    model_directory,
    model_spec,
    require_backend_dependency,
    sha256_file,
)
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
    run_parser.add_argument(
        "--cellpose-model",
        default=None,
        metavar="NAME",
        help=f"Override segmentation.cellpose.model ({', '.join(catalog_names())})",
    )
    run_parser.add_argument(
        "--model-dir",
        type=Path,
        default=None,
        help="Override the model cache directory",
    )
    run_parser.add_argument(
        "--no-model-download",
        action="store_true",
        help="Fail instead of downloading missing weights",
    )
    run_parser.add_argument(
        "--dpi",
        type=float,
        default=None,
        help="Image DPI. µm/px = 25400/DPI. Ignored when a pixel size in µm is set",
    )
    run_parser.add_argument(
        "--background-sigma",
        type=float,
        default=None,
        metavar="PX",
        help="Gaussian background sigma in pixels (default 60 when unset)",
    )

    validate_parser = subparsers.add_parser("validate-config", help="Validate analysis YAML")
    validate_parser.add_argument("config", type=Path)

    models_parser = subparsers.add_parser(
        "models", help="List, download, or locate pretrained Cellpose weights"
    )
    models_sub = models_parser.add_subparsers(dest="models_command", required=True)

    list_parser = models_sub.add_parser("list", help="Show the catalog and local cache state")
    list_parser.add_argument("--model-dir", type=Path, default=None)

    download_parser = models_sub.add_parser("download", help="Download weights with progress")
    download_parser.add_argument("name", choices=catalog_names())
    download_parser.add_argument("--model-dir", type=Path, default=None)
    download_parser.add_argument(
        "--sha256", default=None, help="Require this SHA-256 for the downloaded file"
    )
    download_parser.add_argument(
        "--force", action="store_true", help="Re-download even if a cached copy exists"
    )

    path_parser = models_sub.add_parser("path", help="Print where a model lives")
    path_parser.add_argument("name", choices=catalog_names())
    path_parser.add_argument("--model-dir", type=Path, default=None)
    return parser


def _models_list(model_dir: Path | None) -> int:
    directory = model_directory(model_dir)
    print(f"Model cache: {directory}")
    print()
    header = f"{'name':<12} {'family':<7} {'status':<22} description"
    print(header)
    print("-" * len(header))
    blocked: list[str] = []
    for status in list_models(directory):
        if status.cached:
            state = f"cached ({format_bytes(status.size_bytes)})"
        elif status.incomplete:
            state = f"incomplete ({format_bytes(status.size_bytes)})"
        else:
            state = "not downloaded"
        blocker = backend_dependency_error(status.spec)
        if blocker is not None:
            # A cached weight file is not the same thing as a usable model.
            state += ", unusable"
            blocked.append(f"  {status.spec.name}: {blocker}")
        print(f"{status.spec.name:<12} {status.spec.family:<7} {state:<22} {status.spec.summary}")
    if blocked:
        print()
        print("Missing dependency:")
        for line in blocked:
            print(line)
    print()
    print(
        "Download with: organelle-trace models download <name> "
        "(or set CELLPOSE_LOCAL_MODELS_PATH to share a cache with Cellpose)"
    )
    return 0


def _models_download(args: argparse.Namespace) -> int:
    require_backend_dependency(model_spec(args.name))
    progress = TextProgress(prefix="download")
    resolution = ensure_model(
        args.name,
        directory=args.model_dir,
        auto_download=True,
        expected_sha256=args.sha256,
        progress=progress,
        force_download=args.force,
    )
    progress.finish()
    print(f"Model:    {resolution.name}")
    print(f"Path:     {resolution.path}")
    print(f"Size:     {format_bytes(resolution.size_bytes)}")
    print(f"SHA-256:  {resolution.sha256}")
    print("Pin it with segmentation.cellpose.expected_sha256 to make runs reproducible.")
    return 0


def _models_path(args: argparse.Namespace) -> int:
    directory = model_directory(args.model_dir)
    target = directory / args.name
    if target.is_file():
        print(target)
        print(f"# cached, {format_bytes(target.stat().st_size)}, sha256={sha256_file(target)}")
    else:
        print(target)
        print(
            "# not downloaded yet; run: organelle-trace models download "
            f"{args.name}",
            file=sys.stderr,
        )
    return 0


def _run_overrides(args: argparse.Namespace) -> dict[str, object] | None:
    overrides: dict[str, object] = {}
    cellpose: dict[str, object] = {}
    if args.cellpose_model:
        cellpose["model"] = args.cellpose_model
    if args.model_dir:
        cellpose["model_directory"] = str(args.model_dir)
    if args.no_model_download:
        cellpose["auto_download"] = False
    if cellpose:
        overrides["segmentation"] = {"cellpose": cellpose}
    if args.dpi is not None:
        overrides["input"] = {"dpi": args.dpi}
    if args.background_sigma is not None:
        overrides["preprocess"] = {"background": {"sigma_px": args.background_sigma}}
    return overrides or None


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            print(json.dumps(inspect_image(args.image, args.config), indent=2))
        elif args.command == "run":
            progress = TextProgress(prefix="preparing")
            output = run_pipeline(
                args.image,
                args.config,
                args.output,
                progress=progress,
                overrides=_run_overrides(args),
            )
            progress.finish()
            print(f"Analysis complete: {output}")
        elif args.command == "validate-config":
            config = load_config(args.config)
            print(f"Configuration is valid: {args.config}")
            print(f"Cellpose model: {config['segmentation']['cellpose']['model']}")
        elif args.command == "models":
            if args.models_command == "list":
                return _models_list(args.model_dir)
            if args.models_command == "download":
                return _models_download(args)
            if args.models_command == "path":
                return _models_path(args)
        return 0
    except OrganelleTraceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
