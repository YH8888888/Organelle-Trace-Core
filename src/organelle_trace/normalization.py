from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np


def resolve_baseline_frames(config: dict[str, Any], n_frames: int) -> list[str]:
    """Drop baseline indexes that do not exist, and never treat every frame as baseline.

    A before/after stack should not use the last frame as the reference. When the
    listed frames cover the whole movie, the last frame is removed and a warning
    is returned for the log.
    """

    settings = config["normalization"]
    raw = settings.get("baseline_frames")
    notes: list[str] = []
    if not raw:
        return notes
    kept: list[int] = []
    dropped: list[int] = []
    for item in raw:
        frame = int(item)
        if n_frames <= 0 or frame < 0 or frame >= n_frames:
            dropped.append(frame)
        elif frame not in kept:
            kept.append(frame)
    if dropped:
        span = f"0..{n_frames - 1}" if n_frames else "none"
        notes.append(
            "Baseline frames "
            + ", ".join(str(frame) for frame in dropped)
            + f" are outside this movie ({span}) and were ignored."
        )
    if n_frames > 0 and kept and set(kept) >= set(range(n_frames)):
        removed = kept[-1]
        kept = kept[:-1]
        notes.append(
            "Baseline listed every frame, so the last frame "
            f"({removed}) was removed from the baseline. "
            "A before/after stack should not use the after frame as its own reference."
        )
    settings["baseline_frames"] = kept or None
    return notes


def normalize(rows: list[dict[str, Any]], config: dict[str, Any]) -> None:
    settings = config["normalization"]
    grouped: defaultdict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[int(row["track_id"])].append(row)

    for track_rows in grouped.values():
        track_rows.sort(key=lambda row: int(row["frame"]))
        reference_name = str(settings.get("bleach_reference", "background_corrected_sum"))
        raw = np.asarray([float(row[reference_name]) for row in track_rows], dtype=float)
        times = np.asarray([float(row["time"]) for row in track_rows], dtype=float)
        corrected = raw.copy()
        bleach_slope: float | None = None
        bleach_flag = ""
        method = str(settings.get("bleach_correction", "none"))
        if method == "exponential":
            usable = np.isfinite(raw) & np.isfinite(times) & (raw > 0)
            if np.count_nonzero(usable) >= 3:
                bleach_slope = float(np.polyfit(times[usable], np.log(raw[usable]), 1)[0])
                if bleach_slope < 0:
                    factor = np.exp(bleach_slope * (times - times[0]))
                    corrected = raw / factor
                else:
                    bleach_flag = "bleach_fit_nondecaying"
            else:
                bleach_flag = "bleach_fit_insufficient_points"
        elif method != "none":
            raise ValueError("bleach_correction must be none or exponential")

        baseline_frames = settings.get("baseline_frames")
        baseline_value: float | None = None
        if baseline_frames is not None:
            baseline_values = np.asarray(
                [
                    corrected[index]
                    for index, row in enumerate(track_rows)
                    if int(row["frame"]) in set(baseline_frames)
                ],
                dtype=float,
            )
            baseline_values = baseline_values[np.isfinite(baseline_values)]
            if baseline_values.size:
                if settings.get("baseline_statistic", "median") == "mean":
                    baseline_value = float(np.mean(baseline_values))
                else:
                    baseline_value = float(np.median(baseline_values))

        median = float(np.nanmedian(corrected)) if corrected.size else float("nan")
        mad = float(np.nanmedian(np.abs(corrected - median))) if corrected.size else float("nan")
        robust_scale = 1.4826 * mad
        for index, row in enumerate(track_rows):
            row["bleach_corrected"] = float(corrected[index])
            row["bleach_slope"] = bleach_slope
            row["baseline_value"] = baseline_value
            row["normalization_flags"] = bleach_flag
            if baseline_value is None or not np.isfinite(baseline_value):
                row["delta_f_over_f0"] = None
                row["normalization_flags"] = _append_flag(
                    row["normalization_flags"], "missing_baseline"
                )
            elif abs(baseline_value) <= np.finfo(float).eps:
                row["delta_f_over_f0"] = None
                row["normalization_flags"] = _append_flag(
                    row["normalization_flags"], "baseline_near_zero"
                )
            else:
                row["delta_f_over_f0"] = float(
                    (corrected[index] - baseline_value) / baseline_value
                )
            row["robust_z"] = (
                float((corrected[index] - median) / robust_scale)
                if np.isfinite(robust_scale) and robust_scale > 0
                else None
            )


def _append_flag(existing: str, flag: str) -> str:
    return flag if not existing else f"{existing};{flag}"

