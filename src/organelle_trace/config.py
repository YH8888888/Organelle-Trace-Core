from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

from .exceptions import ConfigurationError
from .model_manager import catalog_names, looks_like_path, normalize_checksum


DEFAULT_CONFIG: dict[str, Any] = {
    "input": {
        "series": 0,
        "axes": None,
        "pixel_size_um": None,
        "pixel_size_x_um": None,
        "pixel_size_y_um": None,
        # Alternative to µm/px. Ignored when an explicit pixel size is set.
        "dpi": None,
        "time_interval_s": None,
        "channel_names": None,
        "exposure_ms": None,
        "gain": None,
        "bioformats": {
            "enabled": False,
            "showinf_executable": "showinf",
        },
    },
    "channels": {"cell": 0, "organelle": 1},
    "preprocess": {
        "drift_correction": {"enabled": False, "max_shift_px": 20},
        "background": {
            "method": "rolling_ball",
            "radius_px": 50.0,
            "sigma_px": 60.0,
        },
        "segmentation_use_background_corrected": True,
        "segmentation_gaussian_sigma_px": 1.0,
    },
    "segmentation": {
        "backend": "threshold",
        "imported_labels_path": None,
        "imported_labels_axes": None,
        "threshold": {
            "method": "otsu",
            "value": None,
            "percentile": 90.0,
            "min_object_size_px": 50,
            "fill_holes": True,
            "max_hole_size_px": 500,
        },
        "cellpose": {
            "model": "cpsam_v2",
            "model_directory": None,
            "auto_download": True,
            "expected_sha256": None,
            "allow_unknown_model": False,
            "gpu": False,
            "batch_size": 8,
            "cellprob_threshold": 0.0,
            "flow_threshold": 0.4,
        },
        "ilastik": {
            "probability_path": None,
            "dataset": None,
            "axes": None,
            "foreground_channel": 0,
            "probability_threshold": 0.5,
            "min_object_size_px": 50,
        },
    },
    "tracking": {
        "backend": "iou",
        "min_iou": 0.05,
        "max_displacement_px": 30.0,
        "max_area_change_fraction": 1.0,
        "max_gap_frames": 0,
        "target": {
            "initial_point_xy": None,
            "initial_label": None,
            "cell_number": None,
        },
        "imported_tracks_path": None,
    },
    "organelle": {
        "mode": "whole_cell",
        "threshold": {
            "method": "otsu",
            "value": None,
            "percentile": 90.0,
            "min_object_size_px": 2,
        },
        "spots": {
            "sigma_px": 1.5,
            "threshold_sigma": 3.0,
            "min_distance_px": 2,
        },
    },
    "qc": {
        "saturation_fraction_warn": 0.001,
        "min_signal_to_background": 1.2,
        "max_cell_area_change_fraction": 0.4,
        "min_focus_score": 0.0,
        "edge_margin_px": 1,
    },
    "normalization": {
        "bleach_correction": "none",
        "bleach_reference": "background_corrected_sum",
        "baseline_frames": None,
        "baseline_statistic": "median",
    },
    "output": {
        "directory": "results",
        "cell_numbers": {
            "enabled": True,
            "color": [255, 230, 0],
            "scale": None,
            # Typical run follows one cell across treatment. Number every cell
            # only when choosing which one that is.
            "label_all": False,
            "show_all_cell_boundaries": False,
        },
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        supplied = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Could not read config {path}: {exc}") from exc
    if not isinstance(supplied, dict):
        raise ConfigurationError("The top level of the YAML config must be a mapping")
    config = _deep_merge(DEFAULT_CONFIG, supplied)
    _validate_config(config)
    config["_config_path"] = str(path.resolve())
    return config


def _validate_cellpose_settings(settings: dict[str, Any]) -> None:
    if not isinstance(settings, dict):
        raise ConfigurationError("segmentation.cellpose must be a mapping")
    model = settings.get("model", "cpsam_v2")
    if not isinstance(model, str) or not model.strip():
        raise ConfigurationError(
            "segmentation.cellpose.model must be a catalog name or a local weight path"
        )
    directory = settings.get("model_directory")
    if directory is not None and (
        not isinstance(directory, str) or not directory.strip()
    ):
        raise ConfigurationError(
            "segmentation.cellpose.model_directory must be a path string or null"
        )
    for key, default in (
        ("auto_download", True),
        ("allow_unknown_model", False),
        ("gpu", False),
    ):
        if not isinstance(settings.get(key, default), bool):
            raise ConfigurationError(f"segmentation.cellpose.{key} must be true or false")
    try:
        normalize_checksum(settings.get("expected_sha256"))
    except ValueError as exc:
        raise ConfigurationError(f"segmentation.cellpose.expected_sha256: {exc}") from exc
    if (
        not looks_like_path(model)
        and model not in catalog_names()
        and not settings.get("allow_unknown_model", False)
    ):
        raise ConfigurationError(
            f"segmentation.cellpose.model {model!r} is not in the built-in catalog "
            f"{catalog_names()}. Use one of those names, a local .pth path, or set "
            "segmentation.cellpose.allow_unknown_model: true to pass an upstream name."
        )


def _validate_config(config: dict[str, Any]) -> None:
    for field in ("pixel_size_um", "pixel_size_x_um", "pixel_size_y_um", "time_interval_s", "dpi"):
        value = config["input"].get(field)
        if value is not None and float(value) <= 0:
            raise ConfigurationError(f"input.{field} must be positive when provided")

    for name in ("cell", "organelle"):
        value = config["channels"].get(name)
        if not isinstance(value, int) or value < 0:
            raise ConfigurationError(f"channels.{name} must be a non-negative integer")

    background = config["preprocess"].get("background", {})
    background_method = background.get("method")
    valid_backgrounds = {"none", "global_median", "gaussian", "rolling_ball"}
    if background_method not in valid_backgrounds:
        raise ConfigurationError(
            f"preprocess.background.method must be one of {sorted(valid_backgrounds)}"
        )
    if background_method == "rolling_ball" and float(
        background.get("radius_px", 0)
    ) <= 0:
        raise ConfigurationError("rolling_ball background requires radius_px > 0")

    segmenters = {"threshold", "cellpose", "imported", "ilastik"}
    backend = config["segmentation"].get("backend")
    if backend not in segmenters:
        raise ConfigurationError(
            f"segmentation.backend must be one of {sorted(segmenters)}, got {backend!r}"
        )
    if backend == "imported" and not config["segmentation"].get("imported_labels_path"):
        raise ConfigurationError("imported segmentation requires imported_labels_path")
    if backend == "ilastik" and not config["segmentation"]["ilastik"].get(
        "probability_path"
    ):
        raise ConfigurationError("ilastik segmentation requires probability_path")
    _validate_cellpose_settings(config["segmentation"].get("cellpose", {}))

    trackers = {"iou", "imported"}
    tracker = config["tracking"].get("backend")
    if tracker not in trackers:
        raise ConfigurationError(
            f"tracking.backend must be one of {sorted(trackers)}, got {tracker!r}"
        )
    if tracker == "imported" and not config["tracking"].get("imported_tracks_path"):
        raise ConfigurationError("imported tracking requires imported_tracks_path")

    modes = {"whole_cell", "threshold", "spots"}
    mode = config["organelle"].get("mode")
    if mode not in modes:
        raise ConfigurationError(
            f"organelle.mode must be one of {sorted(modes)}, got {mode!r}"
        )

    baseline = config["normalization"].get("baseline_frames")
    if baseline is not None and (
        not isinstance(baseline, list)
        or not baseline
        or any(not isinstance(x, int) or x < 0 for x in baseline)
    ):
        raise ConfigurationError("normalization.baseline_frames must be a list of frames")

    _validate_cell_numbers(config["output"].get("cell_numbers", {}))
    _validate_target(config["tracking"].get("target", {}))


def _validate_cell_numbers(settings: Any) -> None:
    if not isinstance(settings, dict):
        raise ConfigurationError("output.cell_numbers must be a mapping")
    for key, default in (
        ("enabled", True),
        ("label_all", False),
        ("show_all_cell_boundaries", False),
    ):
        if not isinstance(settings.get(key, default), bool):
            raise ConfigurationError(f"output.cell_numbers.{key} must be true or false")
    color = settings.get("color", [255, 255, 255])
    if not isinstance(color, (list, tuple)) or len(color) != 3:
        raise ConfigurationError("output.cell_numbers.color must be [R, G, B]")
    for component in color:
        if not isinstance(component, int) or not 0 <= component <= 255:
            raise ConfigurationError(
                "output.cell_numbers.color components must be integers 0-255"
            )
    scale = settings.get("scale")
    if scale is not None and (not isinstance(scale, int) or scale < 1):
        raise ConfigurationError(
            "output.cell_numbers.scale must be null (auto) or an integer >= 1"
        )


def _validate_target(target: Any) -> None:
    if not isinstance(target, dict):
        raise ConfigurationError("tracking.target must be a mapping")
    cell_number = target.get("cell_number")
    if cell_number is not None and (
        not isinstance(cell_number, int) or cell_number < 1
    ):
        raise ConfigurationError(
            "tracking.target.cell_number must be a positive integer or null"
        )


def validate_config(config: dict[str, Any]) -> None:
    """Validate an already-merged config dict (used by override paths)."""

    _validate_config(config)


def public_config(config: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in config.items() if not key.startswith("_")}
