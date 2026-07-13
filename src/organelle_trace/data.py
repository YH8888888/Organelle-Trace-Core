from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


@dataclass
class ResolvedField:
    value: Any
    unit: str | None
    source: str
    conflicts: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "unit": self.unit,
            "source": self.source,
            "conflicts": self.conflicts,
        }


@dataclass
class ImageData:
    path: Path
    data: np.ndarray  # canonical TCZYX
    original_axes: str
    original_shape: tuple[int, ...]
    original_dtype: np.dtype
    metadata: dict[str, ResolvedField]
    ome_xml: str | None = None
    source_paths: list[Path] = field(default_factory=list)

    @property
    def shape(self) -> tuple[int, ...]:
        return tuple(self.data.shape)

    @property
    def max_representable_value(self) -> float | None:
        if np.issubdtype(self.original_dtype, np.integer):
            return float(np.iinfo(self.original_dtype).max)
        return None

    def metadata_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "source_paths": [str(path) for path in (self.source_paths or [self.path])],
            "source_count": len(self.source_paths or [self.path]),
            "canonical_axes": "TCZYX",
            "canonical_shape": list(self.shape),
            "original_axes": self.original_axes,
            "original_shape": list(self.original_shape),
            "original_dtype": str(self.original_dtype),
            "fields": {key: value.as_dict() for key, value in self.metadata.items()},
        }


@dataclass
class PreprocessResult:
    measurement: np.ndarray  # TCZYX float32, registered and background-corrected
    raw_registered: np.ndarray  # TCZYX float32, registered but not subtracted
    segmentation_view: np.ndarray  # TYX float32
    background: np.ndarray  # TCZYX float32
    shifts_yx: np.ndarray  # T,2


@dataclass
class TrackingResult:
    labels: np.ndarray  # TYX uint32, original per-frame labels
    tracked_labels: np.ndarray  # TYX uint32, pixels store track id
    rows: list[dict[str, Any]]
    selected_track_id: int | None


@dataclass
class QuantificationResult:
    rows: list[dict[str, Any]]
    organelle_labels: np.ndarray  # TYX uint32/binary labels within selected cells
