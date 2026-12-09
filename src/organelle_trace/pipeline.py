from __future__ import annotations

import copy
import csv
import hashlib
import importlib.metadata
import json
import platform
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from . import __version__
from .config import load_config, public_config, validate_config
from .io import read_tiff_input, write_label_tiff
from .model_manager import ProgressCallback
from .normalization import normalize, resolve_baseline_frames
from .numbering import cell_inventory
from .preprocess import preprocess
from .qc import apply_qc
from .quantification import per_cell_rows, quantify
from .report import write_report
from .segmentation import resolve_cellpose_model, segment_cells
from .tracking import track_cells
from .visualization import write_overlay_outputs, write_preprocess_diagnostics


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.integer, np.floating)):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"Cannot JSON encode {type(value)!r}")


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, default=_json_default) + "\n",
        encoding="utf-8",
    )


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=_json_default)
    return value


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                fieldnames.append(key)
                seen.add(key)
    with path.open("w", newline="", encoding="utf-8") as handle:
        if not fieldnames:
            handle.write("")
            return
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def _apply_overrides(config: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(config)
    for section, values in overrides.items():
        if isinstance(values, dict) and isinstance(merged.get(section), dict):
            merged[section] = _apply_overrides(merged[section], values)
        else:
            merged[section] = values
    return merged


def _versions() -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for package in ("numpy", "scipy", "tifffile", "PyYAML", "cellpose", "h5py"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    return versions


def inspect_image(
    image_path: str | Path | Sequence[str | Path], config_path: str | Path
) -> dict[str, Any]:
    config = load_config(config_path)
    image = read_tiff_input(image_path, config)
    return image.metadata_dict()


def run_pipeline(
    image_path: str | Path | Sequence[str | Path],
    config_path: str | Path,
    output_directory: str | Path | None = None,
    progress: ProgressCallback | None = None,
    overrides: dict[str, Any] | None = None,
) -> Path:
    config = load_config(config_path)
    if overrides:
        config = _apply_overrides(config, overrides)
        validate_config(config)
    image = read_tiff_input(image_path, config)
    for note in resolve_baseline_frames(config, int(image.data.shape[0])):
        print(note)
    preprocessed = preprocess(image, config)
    resolution = None
    if config["segmentation"]["backend"] == "cellpose":
        # Resolve (and if necessary download) the weights once, outside the
        # segmentation call, so a single progress stream covers the transfer and
        # the provenance record can name the exact file that was used.
        resolution = resolve_cellpose_model(config, progress=progress)
    labels = segment_cells(
        preprocessed, config, progress=progress, resolution=resolution
    )
    tracking = track_cells(labels, config)
    inventory = cell_inventory(tracking.rows, tracking.selected_track_id)
    quantified = quantify(image, preprocessed, tracking, config)
    normalize(quantified.rows, config)
    apply_qc(quantified.rows, image, config)

    output = Path(output_directory or config["output"]["directory"]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    metadata = image.metadata_dict()
    _write_json(output / "metadata.json", metadata)
    (output / "resolved_config.yaml").write_text(
        yaml.safe_dump(public_config(config), sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    provenance = {
        "software": "organelle-trace-core",
        "software_version": __version__,
        "python": sys.version,
        "platform": platform.platform(),
        "package_versions": _versions(),
        "input_path": str(image.path),
        "input_paths": [str(path) for path in (image.source_paths or [image.path])],
        "input_sha256": _sha256(image.path),
        "input_sha256_by_path": {
            str(path): _sha256(path) for path in (image.source_paths or [image.path])
        },
        "config_path": str(Path(config_path).resolve()),
        "config_sha256": _sha256(Path(config_path).resolve()),
        "selected_track_id": tracking.selected_track_id,
        "cell_count": len(inventory),
        "calibration": config.get("_calibration_note"),
        "baseline_frames": config["normalization"].get("baseline_frames"),
        "segmentation": {
            "backend": config["segmentation"]["backend"],
            "model": resolution.provenance() if resolution is not None else None,
        },
    }
    _write_json(output / "provenance.json", provenance)
    if len(image.source_paths) > 1:
        _write_csv(
            output / "input_sequence.csv",
            [
                {
                    "frame": frame,
                    "filename": path.name,
                    "path": str(path),
                    "sha256": provenance["input_sha256_by_path"][str(path)],
                }
                for frame, path in enumerate(image.source_paths)
            ],
        )
    _write_json(
        output / "preprocess.json",
        {
            "drift_shifts_yx": preprocessed.shifts_yx.tolist(),
            "background": config["preprocess"]["background"],
            "segmentation_use_background_corrected": config["preprocess"].get(
                "segmentation_use_background_corrected", True
            ),
        },
    )
    _write_csv(output / "tracks.csv", tracking.rows)
    _write_csv(output / "cells.csv", inventory)
    pixel_x = image.metadata["pixel_size_x_um"].value
    pixel_y = image.metadata["pixel_size_y_um"].value
    pixel_area = (
        float(pixel_x) * float(pixel_y)
        if pixel_x is not None and pixel_y is not None
        else None
    )
    _write_csv(output / "cells_by_frame.csv", per_cell_rows(tracking, quantified, pixel_area))
    _write_csv(output / "measurements.csv", quantified.rows)
    print(f"Cells found: {len(inventory)}")
    qc_rows = [
        {
            "track_id": row["track_id"],
            "frame": row["frame"],
            "qc_pass": row["qc_pass"],
            "qc_flags": row["qc_flags"],
            "metadata_conflict_fields": row["metadata_conflict_fields"],
        }
        for row in quantified.rows
    ]
    _write_csv(output / "qc.csv", qc_rows)
    interval = image.metadata["time_interval_s"].value
    write_label_tiff(output / "cell_labels.ome.tif", tracking.tracked_labels, interval)
    write_label_tiff(
        output / "organelle_labels.ome.tif", quantified.organelle_labels, interval
    )
    write_preprocess_diagnostics(output, preprocessed, config)
    write_overlay_outputs(
        output, preprocessed, tracking, quantified, config, interval
    )
    write_report(
        output / "report.html",
        quantified.rows,
        metadata,
        tracking.selected_track_id,
        overlay_preview="overlay_last_frame.png",
        cells=inventory,
    )
    return output
