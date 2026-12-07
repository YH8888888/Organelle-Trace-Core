from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from scipy import ndimage as ndi
import tifffile

from .data import PreprocessResult
from .exceptions import ConfigurationError, MetadataError, OptionalDependencyError
from .io import _canonicalize
from .model_manager import (
    DEFAULT_MODEL,
    ModelResolution,
    ProgressCallback,
    ensure_model,
    model_spec,
    require_backend_dependency,
)


def otsu_threshold(image: np.ndarray, bins: int = 256) -> float:
    finite = np.asarray(image, dtype=float)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return 0.0
    lower, upper = np.percentile(finite, [0.1, 99.9])
    if not np.isfinite(lower) or not np.isfinite(upper) or lower == upper:
        return float(lower if np.isfinite(lower) else 0.0)
    histogram, edges = np.histogram(finite, bins=bins, range=(lower, upper))
    histogram = histogram.astype(float)
    centers = (edges[:-1] + edges[1:]) / 2.0
    total = histogram.sum()
    cumulative_weight = np.cumsum(histogram)
    cumulative_mean = np.cumsum(histogram * centers)
    mean_total = cumulative_mean[-1]
    denominator = cumulative_weight * (total - cumulative_weight)
    numerator = (mean_total * cumulative_weight - cumulative_mean * total) ** 2
    variance = np.divide(
        numerator,
        denominator,
        out=np.zeros_like(numerator),
        where=denominator > 0,
    )
    return float(centers[int(np.argmax(variance))])


def resolve_threshold(image: np.ndarray, settings: dict[str, Any]) -> float:
    method = str(settings.get("method", "otsu"))
    finite = image[np.isfinite(image)]
    if finite.size == 0:
        return 0.0
    if method == "otsu":
        return otsu_threshold(finite)
    if method == "percentile":
        return float(np.percentile(finite, float(settings.get("percentile", 90.0))))
    if method == "absolute":
        value = settings.get("value")
        if value is None:
            raise ConfigurationError("Absolute threshold requires threshold.value")
        return float(value)
    raise ConfigurationError(
        f"Unsupported threshold method {method!r}; use otsu, percentile, or absolute"
    )


def clean_and_label(
    binary: np.ndarray,
    min_object_size_px: int,
    fill_holes: bool,
    max_hole_size_px: int | None = None,
) -> np.ndarray:
    binary = np.asarray(binary, dtype=bool)
    if fill_holes:
        filled = ndi.binary_fill_holes(binary)
        if max_hole_size_px is None:
            binary = filled
        else:
            holes, hole_count = ndi.label(filled & ~binary)
            if hole_count:
                sizes = np.bincount(holes.ravel())
                keep = sizes <= int(max_hole_size_px)
                keep[0] = False
                binary = binary | keep[holes]
    labels, count = ndi.label(binary)
    if count == 0:
        return labels.astype(np.uint32)
    sizes = np.bincount(labels.ravel())
    keep = sizes >= int(min_object_size_px)
    keep[0] = False
    cleaned = keep[labels]
    relabeled, _ = ndi.label(cleaned)
    return relabeled.astype(np.uint32)


def _threshold_segment(frames: np.ndarray, settings: dict[str, Any]) -> np.ndarray:
    output = np.zeros(frames.shape, dtype=np.uint32)
    for t, frame in enumerate(frames):
        threshold = resolve_threshold(frame, settings)
        output[t] = clean_and_label(
            frame > threshold,
            min_object_size_px=int(settings.get("min_object_size_px", 50)),
            fill_holes=bool(settings.get("fill_holes", True)),
            max_hole_size_px=int(settings.get("max_hole_size_px", 500)),
        )
    return output


def _read_auxiliary_tiff(path: str | Path, axes_override: str | None) -> np.ndarray:
    with tifffile.TiffFile(path) as tif:
        series = tif.series[0]
        data = series.asarray()
        axes = axes_override or series.axes
    if not axes_override and any(axis in str(axes).upper() for axis in "QI"):
        raise MetadataError(
            f"Auxiliary TIFF axes {axes!r} are ambiguous; specify axes in the config"
        )
    canonical = _canonicalize(np.asarray(data), str(axes))
    if canonical.shape[1] != 1 or canonical.shape[2] != 1:
        raise MetadataError("Imported labels must resolve to one channel and one Z plane")
    return canonical[:, 0, 0]


def _imported_segment(settings: dict[str, Any]) -> np.ndarray:
    labels = _read_auxiliary_tiff(
        settings["imported_labels_path"], settings.get("imported_labels_axes")
    )
    if np.any(labels < 0):
        raise MetadataError("Imported labels must be non-negative")
    rounded = np.rint(labels)
    if not np.allclose(labels, rounded):
        raise MetadataError("Imported labels must contain integer object IDs")
    return rounded.astype(np.uint32)


def _ilastik_segment(settings: dict[str, Any]) -> np.ndarray:
    try:
        import h5py
    except ImportError as exc:
        raise OptionalDependencyError(
            "ilastik probability input requires h5py; install organelle-trace-core[ilastik]"
        ) from exc
    ilastik = settings["ilastik"]
    path = Path(ilastik["probability_path"])
    with h5py.File(path, "r") as handle:
        dataset_name = ilastik.get("dataset")
        if dataset_name is None:
            candidates: list[str] = []
            handle.visititems(
                lambda name, obj: candidates.append(name)
                if isinstance(obj, h5py.Dataset)
                else None
            )
            if len(candidates) != 1:
                raise MetadataError(
                    "Set segmentation.ilastik.dataset when the HDF5 file contains "
                    f"{len(candidates)} datasets"
                )
            dataset_name = candidates[0]
        data = np.asarray(handle[dataset_name])
        axes = ilastik.get("axes") or handle[dataset_name].attrs.get("axistags")
    if isinstance(axes, bytes):
        axes = axes.decode("utf-8")
    if not isinstance(axes, str) or not axes.isalpha():
        raise MetadataError(
            "Set segmentation.ilastik.axes explicitly, e.g. TYXC or CTYX"
        )
    canonical = _canonicalize(data, axes)
    channel = int(ilastik.get("foreground_channel", 0))
    probabilities = canonical[:, channel, 0]
    output = np.zeros(probabilities.shape, dtype=np.uint32)
    for t, frame in enumerate(probabilities):
        output[t] = clean_and_label(
            frame >= float(ilastik.get("probability_threshold", 0.5)),
            min_object_size_px=int(ilastik.get("min_object_size_px", 50)),
            fill_holes=True,
        )
    return output


def resolve_cellpose_model(
    config: dict[str, Any], progress: ProgressCallback | None = None
) -> ModelResolution:
    """Resolve the configured Cellpose model to a verified local weight file."""

    settings = config["segmentation"]["cellpose"]
    requested = str(settings.get("model", DEFAULT_MODEL))
    # Check the backbone package before touching the network: a missing dinov3
    # would otherwise surface only after a multi-gigabyte download.
    require_backend_dependency(model_spec(requested))
    return ensure_model(
        requested,
        directory=settings.get("model_directory"),
        auto_download=bool(settings.get("auto_download", True)),
        expected_sha256=settings.get("expected_sha256"),
        progress=progress,
    )


def _cellpose_segment(
    frames: np.ndarray,
    settings: dict[str, Any],
    progress: ProgressCallback | None = None,
    resolution: ModelResolution | None = None,
) -> np.ndarray:
    try:
        from cellpose import models
    except ImportError as exc:
        raise OptionalDependencyError(
            "Cellpose backend requested; install organelle-trace-core[cellpose]"
        ) from exc
    cp = settings["cellpose"]
    if resolution is None:
        resolution = resolve_cellpose_model({"segmentation": settings}, progress=progress)
    model = models.CellposeModel(
        gpu=bool(cp.get("gpu", False)), pretrained_model=str(resolution.path)
    )
    result = model.eval(
        [frame.astype(np.float32) for frame in frames],
        batch_size=int(cp.get("batch_size", 8)),
        cellprob_threshold=float(cp.get("cellprob_threshold", 0.0)),
        flow_threshold=float(cp.get("flow_threshold", 0.4)),
    )
    masks = result[0] if isinstance(result, tuple) else result
    return np.asarray(masks, dtype=np.uint32)


def segment_cells(
    preprocessed: PreprocessResult,
    config: dict[str, Any],
    progress: ProgressCallback | None = None,
    resolution: ModelResolution | None = None,
) -> np.ndarray:
    settings = config["segmentation"]
    backend = settings["backend"]
    if backend == "threshold":
        labels = _threshold_segment(preprocessed.segmentation_view, settings["threshold"])
    elif backend == "imported":
        labels = _imported_segment(settings)
    elif backend == "ilastik":
        labels = _ilastik_segment(settings)
    elif backend == "cellpose":
        labels = _cellpose_segment(
            preprocessed.segmentation_view,
            settings,
            progress=progress,
            resolution=resolution,
        )
    else:  # configuration validation should make this unreachable
        raise ConfigurationError(f"Unknown segmentation backend {backend!r}")
    if labels.shape != preprocessed.segmentation_view.shape:
        raise MetadataError(
            f"Segmentation shape {labels.shape} does not match image TYX "
            f"shape {preprocessed.segmentation_view.shape}"
        )
    return labels.astype(np.uint32, copy=False)
