from __future__ import annotations

from typing import Any

import numpy as np

from .data import ImageData


def apply_qc(rows: list[dict[str, Any]], image: ImageData, config: dict[str, Any]) -> None:
    settings = config["qc"]
    metadata_conflicts = [
        key for key, field in image.metadata.items() if field.conflicts
    ]
    for row in rows:
        flags: list[str] = []
        saturation = row.get("saturation_fraction")
        if saturation is not None and float(saturation) > float(
            settings.get("saturation_fraction_warn", 0.001)
        ):
            flags.append("saturated")
        sbr = row.get("signal_to_background")
        if sbr is None or not np.isfinite(float(sbr)):
            flags.append("signal_background_unresolved")
        elif float(sbr) < float(settings.get("min_signal_to_background", 1.2)):
            flags.append("low_signal_to_background")
        area_change = row.get("area_change_fraction")
        if area_change is not None and float(area_change) > float(
            settings.get("max_cell_area_change_fraction", 0.4)
        ):
            flags.append("cell_area_jump")
        if float(row.get("focus_score", 0.0)) < float(settings.get("min_focus_score", 0.0)):
            flags.append("low_focus")
        if bool(row.get("touches_edge")):
            flags.append("touches_edge")
        if int(row.get("gap_frames", 0)) > 0:
            flags.append("track_gap")
        if config["organelle"]["mode"] != "whole_cell" and int(
            row.get("positive_area_px", 0)
        ) == 0:
            flags.append("no_positive_organelle_pixels")
        normalization_flags = str(row.get("normalization_flags") or "")
        flags.extend(flag for flag in normalization_flags.split(";") if flag)
        if metadata_conflicts:
            flags.append("metadata_conflict")
        row["metadata_conflict_fields"] = ";".join(metadata_conflicts)
        row["qc_flags"] = ";".join(sorted(set(flags)))
        row["qc_pass"] = not flags
