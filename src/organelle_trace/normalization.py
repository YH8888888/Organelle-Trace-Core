from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np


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

