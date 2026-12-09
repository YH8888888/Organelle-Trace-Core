from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np
from scipy import ndimage as ndi

from .data import ImageData, PreprocessResult, QuantificationResult, TrackingResult
from .segmentation import clean_and_label, resolve_threshold


def _time_value(image: ImageData, frame: int) -> tuple[float, str]:
    frame_times = image.metadata["frame_times_s"].value
    if isinstance(frame_times, list) and frame < len(frame_times):
        return float(frame_times[frame]), "s"
    interval = image.metadata["time_interval_s"].value
    if interval is not None:
        return frame * float(interval), "s"
    return float(frame), "frame"


def _local_background(raw_frame: np.ndarray, cell_mask: np.ndarray) -> float:
    ring = ndi.binary_dilation(cell_mask, iterations=5) & ~ndi.binary_dilation(
        cell_mask, iterations=1
    )
    values = raw_frame[ring]
    values = values[np.isfinite(values)]
    if values.size == 0:
        values = raw_frame[~cell_mask]
        values = values[np.isfinite(values)]
    return float(np.median(values)) if values.size else float("nan")


def _organelle_mask(
    corrected_frame: np.ndarray, cell_mask: np.ndarray, settings: dict[str, Any]
) -> tuple[np.ndarray, int, float | None]:
    mode = settings["mode"]
    if mode == "whole_cell":
        return cell_mask.copy(), 0, None
    if mode == "threshold":
        values = corrected_frame[cell_mask]
        threshold = resolve_threshold(values, settings["threshold"])
        labels = clean_and_label(
            (corrected_frame > threshold) & cell_mask,
            min_object_size_px=int(settings["threshold"].get("min_object_size_px", 2)),
            fill_holes=False,
        )
        return labels > 0, int(labels.max()), threshold
    if mode == "spots":
        spot = settings["spots"]
        sigma = float(spot.get("sigma_px", 1.5))
        response = -ndi.gaussian_laplace(corrected_frame, sigma=sigma)
        values = response[cell_mask]
        median = float(np.median(values)) if values.size else 0.0
        mad = float(np.median(np.abs(values - median))) if values.size else 0.0
        robust_sigma = max(1.4826 * mad, np.finfo(float).eps)
        threshold = median + float(spot.get("threshold_sigma", 3.0)) * robust_sigma
        positive = (response > threshold) & cell_mask
        labels = clean_and_label(positive, min_object_size_px=1, fill_holes=False)
        distance = max(1, int(spot.get("min_distance_px", 2)))
        maxima = response == ndi.maximum_filter(response, size=2 * distance + 1)
        count = int(np.count_nonzero(maxima & positive))
        return labels > 0, count, threshold
    raise ValueError(f"Unknown organelle mode {mode!r}")


def quantify(
    image: ImageData,
    preprocessed: PreprocessResult,
    tracking: TrackingResult,
    config: dict[str, Any],
) -> QuantificationResult:
    organelle_channel = int(config["channels"]["organelle"])
    cell_channel = int(config["channels"]["cell"])
    raw_organelle = preprocessed.raw_registered[:, organelle_channel, 0]
    corrected_organelle = preprocessed.measurement[:, organelle_channel, 0]
    background_organelle = preprocessed.background[:, organelle_channel, 0]
    raw_cell = preprocessed.raw_registered[:, cell_channel, 0]
    selected = tracking.selected_track_id
    source_rows = [
        row for row in tracking.rows if selected is None or row["track_id"] == selected
    ]
    source_rows.sort(key=lambda row: (int(row["track_id"]), int(row["frame"])))

    pixel_x = image.metadata["pixel_size_x_um"].value
    pixel_y = image.metadata["pixel_size_y_um"].value
    pixel_area = (
        float(pixel_x) * float(pixel_y)
        if pixel_x is not None and pixel_y is not None
        else None
    )
    max_value = image.max_representable_value
    rows: list[dict[str, Any]] = []
    organelle_labels = np.zeros(tracking.tracked_labels.shape, dtype=np.uint32)
    next_object_id: defaultdict[int, int] = defaultdict(lambda: 1)

    for track_row in source_rows:
        frame = int(track_row["frame"])
        track_id = int(track_row["track_id"])
        cell_mask = tracking.tracked_labels[frame] == track_id
        corrected_values = corrected_organelle[frame][cell_mask]
        raw_values = raw_organelle[frame][cell_mask]
        background_values = background_organelle[frame][cell_mask]
        positive_mask, object_count, threshold = _organelle_mask(
            corrected_organelle[frame], cell_mask, config["organelle"]
        )
        positive_values = corrected_organelle[frame][positive_mask]

        local_background = _local_background(raw_organelle[frame], cell_mask)
        raw_mean = float(np.mean(raw_values)) if raw_values.size else float("nan")
        sbr = (
            raw_mean / local_background
            if np.isfinite(local_background) and local_background > 0
            else float("nan")
        )
        focus_values = ndi.laplace(raw_cell[frame].astype(np.float32))[cell_mask]
        focus_score = float(np.var(focus_values)) if focus_values.size else float("nan")
        margin = int(config["qc"].get("edge_margin_px", 1))
        if margin > 0:
            edge_mask = np.zeros(cell_mask.shape, dtype=bool)
            edge_mask[:margin] = True
            edge_mask[-margin:] = True
            edge_mask[:, :margin] = True
            edge_mask[:, -margin:] = True
            touches_edge = bool(np.any(cell_mask & edge_mask))
        else:
            touches_edge = False

        connected, count = ndi.label(positive_mask)
        for object_id in range(1, count + 1):
            mask = connected == object_id
            organelle_labels[frame][mask] = next_object_id[frame]
            next_object_id[frame] += 1

        time_value, time_unit = _time_value(image, frame)
        area_px = int(cell_mask.sum())
        row = dict(track_row)
        row.update(
            {
                "time": time_value,
                "time_unit": time_unit,
                "cell_area_um2": area_px * pixel_area if pixel_area is not None else None,
                "raw_sum": float(np.sum(raw_values)),
                "raw_mean": raw_mean,
                "background_surface_mean": float(np.mean(background_values)),
                "local_background_raw": local_background,
                "background_corrected_sum": float(np.sum(corrected_values)),
                "background_corrected_mean": float(np.mean(corrected_values)),
                "background_corrected_median": float(np.median(corrected_values)),
                "background_corrected_p95": float(np.percentile(corrected_values, 95)),
                "positive_area_px": int(positive_mask.sum()),
                "positive_area_um2": (
                    int(positive_mask.sum()) * pixel_area if pixel_area is not None else None
                ),
                "positive_fraction": float(positive_mask.sum() / max(area_px, 1)),
                "positive_sum": float(np.sum(positive_values)) if positive_values.size else 0.0,
                "positive_mean": (
                    float(np.mean(positive_values)) if positive_values.size else None
                ),
                "organelle_object_count": int(object_count),
                "organelle_threshold": threshold,
                "signal_to_background": sbr,
                "saturation_fraction": (
                    float(
                        np.count_nonzero(raw_values >= max_value * 0.999)
                        / max(raw_values.size, 1)
                    )
                    if max_value is not None
                    else None
                ),
                "focus_score": focus_score,
                "touches_edge": touches_edge,
            }
        )
        rows.append(row)
    return QuantificationResult(rows=rows, organelle_labels=organelle_labels)


_INTENSITY_COLUMNS = (
    "raw_sum",
    "raw_mean",
    "background_corrected_sum",
    "background_corrected_mean",
    "background_corrected_median",
    "positive_sum",
    "positive_mean",
    "signal_to_background",
    "delta_f_over_f0",
    "focus_score",
)


def per_cell_rows(
    tracking: TrackingResult,
    quantified: QuantificationResult,
    pixel_area: float | None,
) -> list[dict[str, Any]]:
    """One row per cell per frame, including cells that were not the tracked target.

    Intensity columns are filled only for cells that quantification measured
    (the selected track). Real area is empty when no pixel size is known.
    """

    measured = {
        (int(row["track_id"]), int(row["frame"])): row for row in quantified.rows
    }
    selected = tracking.selected_track_id
    table: list[dict[str, Any]] = []
    ordered = sorted(
        tracking.rows,
        key=lambda row: (int(row["track_id"]), int(row["frame"])),
    )
    for row in ordered:
        track_id = int(row["track_id"])
        frame = int(row["frame"])
        area_px = int(row["area_px"])
        extra = measured.get((track_id, frame), {})
        record: dict[str, Any] = {
            "cell_number": track_id,
            "frame": frame,
            "area_px": area_px,
            "area_um2": area_px * pixel_area if pixel_area is not None else None,
            "centroid_x": row.get("centroid_x"),
            "centroid_y": row.get("centroid_y"),
            "is_target": selected is not None and track_id == int(selected),
        }
        for name in _INTENSITY_COLUMNS:
            record[name] = extra.get(name)
        table.append(record)
    return table
