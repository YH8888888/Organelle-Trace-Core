#!/usr/bin/env python
"""Summarise an Organelle Trace results folder as JSON. Reads only.

Usage:
    python scripts/summarize_outputs.py RESULTS_DIR

Designed for an agent: one call, compact, stable keys, no plots. It never
recomputes science - every number it prints comes from a file the pipeline
already wrote.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

EXPECTED = (
    "measurements.csv",
    "qc.csv",
    "cells.csv",
    "tracks.csv",
    "metadata.json",
    "provenance.json",
    "report.html",
    "overlay_frame0.png",
    "overlay_last_frame.png",
    "cell_labels.ome.tif",
)


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _numbers(rows: list[dict[str, str]], column: str) -> list[float]:
    values: list[float] = []
    for row in rows:
        raw = row.get(column)
        if raw in (None, ""):
            continue
        try:
            values.append(float(raw))
        except ValueError:
            continue
    return values


def _trend(values: list[float], threshold: float = 0.10) -> str:
    if len(values) < 2:
        return "insufficient_data"
    first, last = values[0], values[-1]
    if abs(first) < 1e-12:
        return "flat" if abs(last) < 1e-12 else "increasing"
    change = (last - first) / abs(first)
    if change > threshold:
        return "increasing"
    if change < -threshold:
        return "decreasing"
    return "flat"


def summarise(results: Path) -> dict[str, Any]:
    rows = _read_rows(results / "measurements.csv")
    qc_rows = _read_rows(results / "qc.csv")
    cells = _read_rows(results / "cells.csv")
    provenance = _read_json(results / "provenance.json")
    metadata = _read_json(results / "metadata.json")

    summary: dict[str, Any] = {
        "results_dir": str(results.resolve()),
        "files_present": {name: (results / name).exists() for name in EXPECTED},
    }
    summary["missing_files"] = [
        name for name, present in summary["files_present"].items() if not present
    ]

    if cells:
        selected = [cell["cell_number"] for cell in cells if cell.get("selected") == "yes"]
        summary["cells"] = {
            "count": len(cells),
            "numbers": [int(cell["cell_number"]) for cell in cells],
            "selected": int(selected[0]) if selected else None,
            "mean_area_px": {
                cell["cell_number"]: round(float(cell["mean_area_px"]), 1)
                for cell in cells
                if cell.get("mean_area_px")
            },
        }

    if rows:
        times = _numbers(rows, "time")
        summary["frames_measured"] = len(rows)
        summary["time_span"] = {
            "unit": rows[0].get("time_unit", ""),
            "first": times[0] if times else None,
            "last": times[-1] if times else None,
        }

        corrected = _numbers(rows, "background_corrected_sum")
        summary["background_corrected_sum"] = {
            "first": corrected[0] if corrected else None,
            "last": corrected[-1] if corrected else None,
            "min": min(corrected) if corrected else None,
            "max": max(corrected) if corrected else None,
            "trend": _trend(corrected),
        }

        delta = _numbers(rows, "delta_f_over_f0")
        summary["delta_f_over_f0"] = {
            "available": bool(delta),
            "first": delta[0] if delta else None,
            "last": delta[-1] if delta else None,
            "peak": max(delta) if delta else None,
        }

        sbr = _numbers(rows, "signal_to_background")
        summary["signal_to_background"] = {
            "min": round(min(sbr), 2) if sbr else None,
            "median": round(sorted(sbr)[len(sbr) // 2], 2) if sbr else None,
        }
        summary["columns"] = list(rows[0].keys())

    if qc_rows:
        passed = sum(1 for row in qc_rows if row.get("qc_pass") == "True")
        flags: Counter[str] = Counter()
        for row in qc_rows:
            flags.update(flag for flag in (row.get("qc_flags") or "").split(";") if flag)
        summary["qc"] = {
            "frames": len(qc_rows),
            "pass": passed,
            "fail": len(qc_rows) - passed,
            "flags": dict(flags.most_common()),
        }

    if provenance:
        summary["provenance"] = {
            "software_version": provenance.get("software_version"),
            "selected_track_id": provenance.get("selected_track_id"),
            "cell_count": provenance.get("cell_count"),
            "segmentation": provenance.get("segmentation"),
            "input_sha256": str(provenance.get("input_sha256", ""))[:16],
        }

    fields = metadata.get("fields", {})
    conflicts = [name for name, field in fields.items() if field.get("conflicts")]
    unknown = [name for name, field in fields.items() if field.get("source") == "unknown"]
    if fields:
        summary["metadata"] = {
            "original_axes": metadata.get("original_axes"),
            "canonical_shape": metadata.get("canonical_shape"),
            "conflicts": conflicts,
            "unknown": unknown,
        }

    warnings: list[str] = []
    if not rows:
        warnings.append("measurements.csv is empty or missing; nothing was quantified")
    if rows and not _numbers(rows, "delta_f_over_f0"):
        warnings.append(
            "delta_f_over_f0 is empty; set normalization.baseline_frames to get it"
        )
    if conflicts:
        warnings.append(f"metadata conflicts: {', '.join(conflicts)}")
    if unknown:
        warnings.append(f"metadata unavailable: {', '.join(unknown)}")
    if summary.get("qc", {}).get("fail"):
        warnings.append(
            f"{summary['qc']['fail']} frame(s) failed QC; see qc.csv for flags"
        )
    summary["warnings"] = warnings
    return summary


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    results = Path(argv[1])
    if not results.is_dir():
        print(json.dumps({"error": f"not a directory: {results}"}))
        return 1
    print(json.dumps(summarise(results), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
