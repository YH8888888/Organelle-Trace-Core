#!/usr/bin/env python
"""Report whether this machine can run Organelle Trace Core. Prints JSON only.

Never downloads anything: a missing Cellpose weight is reported as
``cached: false`` and left that way.

Usage:
    python scripts/check_ready.py [--json]

Exit code is 0 when the core can run, 1 when a hard requirement is missing.
"""

from __future__ import annotations

import importlib
import json
import platform
import sys
from typing import Any

REQUIRED = ("numpy", "scipy", "tifffile", "yaml")
OPTIONAL = ("cellpose", "torch", "h5py")


def _version(module: str) -> str | None:
    try:
        imported = importlib.import_module(module)
    except Exception:  # noqa: BLE001 - any import failure means "unavailable"
        return None
    return str(getattr(imported, "__version__", "unknown"))


def collect() -> dict[str, Any]:
    report: dict[str, Any] = {
        "python": sys.version.split()[0],
        "python_ok": sys.version_info >= (3, 10),
        "platform": platform.platform(),
        "packages": {name: _version(name) for name in REQUIRED},
        "optional_packages": {name: _version(name) for name in OPTIONAL},
    }

    try:
        from organelle_trace import __version__

        report["organelle_trace"] = __version__
    except Exception as error:  # noqa: BLE001
        report["organelle_trace"] = None
        report["organelle_trace_error"] = f"{type(error).__name__}: {error}"

    report["cellpose_ready"] = report["optional_packages"].get("cellpose") is not None

    if report.get("organelle_trace"):
        try:
            from organelle_trace.model_manager import list_models, model_directory

            statuses = list_models()
            report["model_directory"] = str(model_directory())
            report["models"] = [
                {
                    "name": status.spec.name,
                    "cached": status.cached,
                    "size_bytes": status.size_bytes,
                    "requires_dinov3": status.spec.requires_dinov3,
                }
                for status in statuses
            ]
        except Exception as error:  # noqa: BLE001
            report["models_error"] = f"{type(error).__name__}: {error}"

    missing = [name for name, version in report["packages"].items() if version is None]
    report["missing_required"] = missing
    report["ready"] = report["python_ok"] and not missing and bool(report.get("organelle_trace"))
    return report


def main(argv: list[str]) -> int:
    report = collect()
    if "--json" in argv or len(argv) == 1:
        print(json.dumps(report, indent=2))
    else:
        print(f"ready: {report['ready']}")
        print(f"python: {report['python']} (ok: {report['python_ok']})")
        print(f"missing required: {report['missing_required'] or 'none'}")
        print(f"cellpose: {report['optional_packages'].get('cellpose') or 'not installed'}")
        for model in report.get("models", []):
            state = "cached" if model["cached"] else "not cached"
            print(f"  {model['name']:12s} {state}")
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
