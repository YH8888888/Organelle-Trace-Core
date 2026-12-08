from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment

from .data import TrackingResult
from .exceptions import ConfigurationError, MetadataError


@dataclass
class ObjectState:
    label_id: int
    area: int
    centroid_yx: tuple[float, float]
    mask: np.ndarray


def _objects(frame: np.ndarray) -> list[ObjectState]:
    objects: list[ObjectState] = []
    for label_id in np.unique(frame):
        if label_id == 0:
            continue
        mask = frame == label_id
        coordinates = np.argwhere(mask)
        if coordinates.size == 0:
            continue
        centroid = tuple(float(x) for x in coordinates.mean(axis=0))
        objects.append(
            ObjectState(
                label_id=int(label_id),
                area=int(mask.sum()),
                centroid_yx=(centroid[0], centroid[1]),
                mask=mask,
            )
        )
    return objects


def _link_metrics(previous: ObjectState, current: ObjectState) -> tuple[float, float, float]:
    intersection = int(np.count_nonzero(previous.mask & current.mask))
    union = previous.area + current.area - intersection
    iou = intersection / union if union else 0.0
    displacement = float(
        np.linalg.norm(np.asarray(previous.centroid_yx) - np.asarray(current.centroid_yx))
    )
    area_change = abs(current.area - previous.area) / max(previous.area, 1)
    return iou, displacement, area_change


def _select_target(
    labels: np.ndarray, rows: list[dict[str, Any]], settings: dict[str, Any]
) -> int | None:
    target = settings.get("target", {})
    cell_number = target.get("cell_number")
    initial_label = target.get("initial_label")
    point = target.get("initial_point_xy")
    if cell_number is not None:
        # Numbers shown on the overlay are track ids, so a user can read a number
        # off the image and paste it into the config instead of clicking.
        known = sorted({int(row["track_id"]) for row in rows})
        if int(cell_number) not in known:
            raise ConfigurationError(
                f"tracking.target.cell_number {cell_number} was not found; "
                f"available cell numbers are {known}"
            )
        return int(cell_number)
    if initial_label is None and point is not None:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ConfigurationError("tracking.target.initial_point_xy must be [x, y]")
        x, y = (int(round(float(point[0]))), int(round(float(point[1]))))
        if y < 0 or x < 0 or y >= labels.shape[1] or x >= labels.shape[2]:
            raise ConfigurationError("tracking target point falls outside the image")
        initial_label = int(labels[0, y, x])
        if initial_label == 0:
            raise ConfigurationError(
                "tracking target point is on background in frame 0; choose a point inside a cell"
            )
    if initial_label is not None:
        for row in rows:
            if row["frame"] == 0 and row["label_id"] == int(initial_label):
                return int(row["track_id"])
        raise ConfigurationError(f"Initial label {initial_label} was not found in frame 0")
    unique_tracks = sorted({int(row["track_id"]) for row in rows})
    if len(unique_tracks) == 1:
        return unique_tracks[0]
    if not unique_tracks:
        raise ConfigurationError("Segmentation produced no trackable cells")
    raise ConfigurationError(
        "Multiple tracks were found. Set tracking.target.cell_number to the "
        "number drawn on the cell (or tracking.target.initial_point_xy=[x, y] "
        "to click it). To print a number on every cell first, set "
        "output.cell_numbers.label_all: true."
    )


def _track_iou(labels: np.ndarray, settings: dict[str, Any]) -> TrackingResult:
    tracked = np.zeros_like(labels, dtype=np.uint32)
    rows: list[dict[str, Any]] = []
    next_track_id = 1
    active: dict[int, tuple[int, ObjectState]] = {}

    for frame_index in range(labels.shape[0]):
        current = _objects(labels[frame_index])
        eligible = [
            (track_id, last_frame, state)
            for track_id, (last_frame, state) in active.items()
            if frame_index - last_frame - 1 <= int(settings.get("max_gap_frames", 0))
        ]
        assigned_current: set[int] = set()
        assigned_tracks: set[int] = set()
        matches: list[tuple[int, int, float, float, float, int]] = []

        if eligible and current:
            costs = np.full((len(eligible), len(current)), 1e6, dtype=float)
            metrics: dict[tuple[int, int], tuple[float, float, float]] = {}
            for i, (_, _, previous) in enumerate(eligible):
                for j, candidate in enumerate(current):
                    iou, displacement, area_change = _link_metrics(previous, candidate)
                    metrics[(i, j)] = (iou, displacement, area_change)
                    passes_overlap = iou >= float(settings.get("min_iou", 0.05))
                    passes_distance = displacement <= float(
                        settings.get("max_displacement_px", 30.0)
                    )
                    passes_area = area_change <= float(
                        settings.get("max_area_change_fraction", 1.0)
                    )
                    if (passes_overlap or passes_distance) and passes_area:
                        distance_term = displacement / max(
                            float(settings.get("max_displacement_px", 30.0)), 1e-6
                        )
                        costs[i, j] = (1.0 - iou) + distance_term + area_change
            row_indices, column_indices = linear_sum_assignment(costs)
            for i, j in zip(row_indices, column_indices):
                if costs[i, j] >= 1e6:
                    continue
                track_id, last_frame, _ = eligible[i]
                iou, displacement, area_change = metrics[(i, j)]
                gap = frame_index - last_frame - 1
                matches.append((track_id, j, iou, displacement, area_change, gap))
                assigned_current.add(j)
                assigned_tracks.add(track_id)

        for track_id, index, iou, displacement, area_change, gap in matches:
            obj = current[index]
            tracked[frame_index][obj.mask] = track_id
            rows.append(
                {
                    "track_id": track_id,
                    "frame": frame_index,
                    "label_id": obj.label_id,
                    "centroid_y": obj.centroid_yx[0],
                    "centroid_x": obj.centroid_yx[1],
                    "area_px": obj.area,
                    "link_iou": iou,
                    "displacement_px": displacement,
                    "area_change_fraction": area_change,
                    "gap_frames": gap,
                }
            )
            active[track_id] = (frame_index, obj)

        for index, obj in enumerate(current):
            if index in assigned_current:
                continue
            track_id = next_track_id
            next_track_id += 1
            tracked[frame_index][obj.mask] = track_id
            rows.append(
                {
                    "track_id": track_id,
                    "frame": frame_index,
                    "label_id": obj.label_id,
                    "centroid_y": obj.centroid_yx[0],
                    "centroid_x": obj.centroid_yx[1],
                    "area_px": obj.area,
                    "link_iou": None,
                    "displacement_px": None,
                    "area_change_fraction": None,
                    "gap_frames": 0,
                }
            )
            active[track_id] = (frame_index, obj)

        active = {
            track_id: value
            for track_id, value in active.items()
            if frame_index - value[0] <= int(settings.get("max_gap_frames", 0)) + 1
        }

    selected = _select_target(labels, rows, settings)
    return TrackingResult(labels, tracked, rows, selected)


def _track_imported(labels: np.ndarray, settings: dict[str, Any]) -> TrackingResult:
    path = Path(settings["imported_tracks_path"])
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    required = {"track_id", "frame", "label_id"}
    if not rows or not required.issubset(rows[0]):
        raise MetadataError(
            f"Imported tracks CSV must contain columns {sorted(required)}"
        )
    parsed: list[dict[str, Any]] = []
    tracked = np.zeros_like(labels, dtype=np.uint32)
    for source in rows:
        track_id = int(source["track_id"])
        frame = int(source["frame"])
        label_id = int(source["label_id"])
        if frame < 0 or frame >= labels.shape[0]:
            raise MetadataError(f"Imported track frame {frame} is outside the movie")
        mask = labels[frame] == label_id
        if not np.any(mask):
            raise MetadataError(
                f"Imported track references missing label {label_id} in frame {frame}"
            )
        coordinates = np.argwhere(mask)
        centroid = coordinates.mean(axis=0)
        tracked[frame][mask] = track_id
        parsed.append(
            {
                "track_id": track_id,
                "frame": frame,
                "label_id": label_id,
                "centroid_y": float(centroid[0]),
                "centroid_x": float(centroid[1]),
                "area_px": int(mask.sum()),
                "link_iou": _maybe_float(source.get("link_iou")),
                "displacement_px": _maybe_float(source.get("displacement_px")),
                "area_change_fraction": _maybe_float(source.get("area_change_fraction")),
                "gap_frames": int(source.get("gap_frames") or 0),
            }
        )
    selected = _select_target(labels, parsed, settings)
    return TrackingResult(labels, tracked, parsed, selected)


def _maybe_float(value: str | None) -> float | None:
    return None if value in {None, ""} else float(value)


def track_cells(labels: np.ndarray, config: dict[str, Any]) -> TrackingResult:
    settings = config["tracking"]
    if settings["backend"] == "iou":
        return _track_iou(labels, settings)
    if settings["backend"] == "imported":
        return _track_imported(labels, settings)
    raise ConfigurationError(f"Unknown tracking backend {settings['backend']!r}")
