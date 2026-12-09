from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import tifffile

from .adapters.bioformats import extract_ome_xml
from .data import ImageData, ResolvedField
from .exceptions import MetadataError


CANONICAL_AXES = "TCZYX"
# 1 inch = 25400 micrometres. µm/px = 25400 / DPI.
UM_PER_INCH = 25400.0


def calibration_from_dpi(config: dict[str, Any]) -> tuple[float | None, str | None]:
    """Return ``(µm per pixel, log line)`` for ``input.dpi``.

    Explicit ``pixel_size_um`` / ``pixel_size_x_um`` / ``pixel_size_y_um`` win
    and the DPI value is not applied. ``(None, None)`` means DPI was not set.
    """

    dpi = config["input"].get("dpi")
    if dpi is None:
        return None, None
    dpi_value = float(dpi)
    explicit = [
        name
        for name in ("pixel_size_um", "pixel_size_x_um", "pixel_size_y_um")
        if config["input"].get(name) is not None
    ]
    if explicit:
        return None, (
            "Calibration: explicit "
            + ", ".join(f"input.{name}" for name in explicit)
            + f" takes precedence over input.dpi ({dpi_value:g}). DPI was ignored."
        )
    microns = UM_PER_INCH / dpi_value
    return microns, (
        f"Calibration: pixel size from DPI {dpi_value:g} is {microns:.6g} µm/px (25400/DPI)."
    )


def _strip_namespace(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _length_to_um(value: str, unit: str | None) -> float:
    factors = {
        None: 1.0,
        "µm": 1.0,
        "um": 1.0,
        "micrometer": 1.0,
        "nm": 1e-3,
        "mm": 1e3,
        "cm": 1e4,
        "m": 1e6,
    }
    return float(value) * factors.get(unit, 1.0)


def _time_to_s(value: str, unit: str | None) -> float:
    factors = {
        None: 1.0,
        "s": 1.0,
        "second": 1.0,
        "ms": 1e-3,
        "millisecond": 1e-3,
        "µs": 1e-6,
        "us": 1e-6,
        "min": 60.0,
        "minute": 60.0,
        "h": 3600.0,
        "hour": 3600.0,
    }
    return float(value) * factors.get(unit, 1.0)


def parse_ome_metadata(ome_xml: str | None) -> dict[str, Any]:
    if not ome_xml:
        return {}
    try:
        root = ET.fromstring(ome_xml)
    except ET.ParseError:
        return {}
    pixels = next((e for e in root.iter() if _strip_namespace(e.tag) == "Pixels"), None)
    if pixels is None:
        return {}
    out: dict[str, Any] = {}
    if pixels.get("PhysicalSizeX"):
        out["pixel_size_x_um"] = _length_to_um(
            pixels.get("PhysicalSizeX", "nan"), pixels.get("PhysicalSizeXUnit")
        )
    if pixels.get("PhysicalSizeY"):
        out["pixel_size_y_um"] = _length_to_um(
            pixels.get("PhysicalSizeY", "nan"), pixels.get("PhysicalSizeYUnit")
        )
    if pixels.get("TimeIncrement"):
        out["time_interval_s"] = _time_to_s(
            pixels.get("TimeIncrement", "nan"), pixels.get("TimeIncrementUnit")
        )
    channel_names = []
    exposures: dict[int, float] = {}
    delta_times: dict[int, float] = {}
    for element in pixels:
        kind = _strip_namespace(element.tag)
        if kind == "Channel":
            channel_names.append(element.get("Name") or element.get("ID") or "")
        elif kind == "Plane":
            if element.get("DeltaT") is not None and element.get("TheT") is not None:
                delta_times[int(element.get("TheT", "0"))] = _time_to_s(
                    element.get("DeltaT", "nan"), element.get("DeltaTUnit")
                )
            if element.get("ExposureTime") is not None and element.get("TheC") is not None:
                # OME exposure time is commonly seconds; unit is explicit when present.
                value_ms = 1000.0 * _time_to_s(
                    element.get("ExposureTime", "nan"),
                    element.get("ExposureTimeUnit", "s"),
                )
                exposures.setdefault(int(element.get("TheC", "0")), value_ms)
    if channel_names:
        out["channel_names"] = channel_names
    if exposures:
        out["exposure_ms"] = exposures
    if delta_times and sorted(delta_times) == list(range(max(delta_times) + 1)):
        out["frame_times_s"] = [delta_times[k] for k in sorted(delta_times)]
    return out


def _resolution_pixel_size_um(page: tifffile.TiffPage) -> float | None:
    try:
        x_resolution = page.tags["XResolution"].value
        x_pixels_per_unit = float(x_resolution[0]) / float(x_resolution[1])
        unit = int(page.tags["ResolutionUnit"].value)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    if not math.isfinite(x_pixels_per_unit) or x_pixels_per_unit <= 0:
        return None
    if unit == 2:  # inch
        return 25400.0 / x_pixels_per_unit
    if unit == 3:  # centimetre
        return 10000.0 / x_pixels_per_unit
    return None


def _canonicalize(array: np.ndarray, axes: str) -> np.ndarray:
    axes = axes.upper()
    if len(axes) != array.ndim:
        raise MetadataError(
            f"Axes {axes!r} has length {len(axes)} but data has {array.ndim} dimensions"
        )
    if len(set(axes)) != len(axes):
        raise MetadataError(f"Axes must not contain duplicates: {axes!r}")
    if "S" in axes and "C" not in axes:
        axes = axes.replace("S", "C")
    unknown = set(axes) - set(CANONICAL_AXES)
    if unknown:
        raise MetadataError(
            f"Ambiguous/unsupported axes {sorted(unknown)} in {axes!r}; set input.axes explicitly"
        )
    for axis in CANONICAL_AXES:
        if axis not in axes:
            array = np.expand_dims(array, axis=array.ndim)
            axes += axis
    permutation = [axes.index(axis) for axis in CANONICAL_AXES]
    return np.transpose(array, permutation)


def _values_differ(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return False
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return not math.isclose(float(left), float(right), rel_tol=1e-5, abs_tol=1e-8)
    return left != right


def _resolve(
    name: str,
    unit: str | None,
    embedded: Any,
    bioformats: Any,
    manual: Any,
) -> ResolvedField:
    candidates = [
        ("embedded", embedded),
        ("bioformats", bioformats),
        ("manual", manual),
    ]
    available = [(source, value) for source, value in candidates if value is not None]
    if not available:
        return ResolvedField(value=None, unit=unit, source="unknown")
    # Explicit manual values override standardized and vendor values.
    source, value = available[-1]
    conflicts = [
        {"source": other_source, "value": other_value}
        for other_source, other_value in available[:-1]
        if _values_differ(value, other_value)
    ]
    return ResolvedField(value=value, unit=unit, source=source, conflicts=conflicts)


def read_tiff(path: str | Path, config: dict[str, Any]) -> ImageData:
    dpi_um, note = calibration_from_dpi(config)
    if note:
        config["_calibration_note"] = note
        print(note)
    path = Path(path)
    if not path.exists():
        raise MetadataError(f"Input image does not exist: {path}")
    series_index = int(config["input"].get("series", 0))
    with tifffile.TiffFile(path) as tif:
        if series_index >= len(tif.series):
            raise MetadataError(
                f"Requested series {series_index}, but file contains {len(tif.series)} series"
            )
        series = tif.series[series_index]
        array = series.asarray()
        detected_axes = str(series.axes)
        ome_xml = tif.ome_metadata
        imagej_metadata = dict(tif.imagej_metadata or {})
        resolution_pixel_size = _resolution_pixel_size_um(tif.pages[0])

    axes_override = config["input"].get("axes")
    axes = str(axes_override or detected_axes)
    if not axes_override and any(axis in axes.upper() for axis in "QI"):
        raise MetadataError(
            f"TIFF reports ambiguous axes {detected_axes!r}. Set input.axes explicitly, "
            "for example TYX, TCYX, or TZYX."
        )
    canonical = _canonicalize(np.asarray(array), axes)
    if canonical.shape[2] != 1:
        raise MetadataError(
            f"Core v0.1 supports 2D+time only; received Z={canonical.shape[2]}"
        )

    embedded = parse_ome_metadata(ome_xml)
    if embedded.get("pixel_size_x_um") is None:
        embedded["pixel_size_x_um"] = resolution_pixel_size
    if embedded.get("pixel_size_y_um") is None:
        embedded["pixel_size_y_um"] = resolution_pixel_size
    if embedded.get("time_interval_s") is None:
        embedded["time_interval_s"] = imagej_metadata.get("finterval")

    bf_metadata: dict[str, Any] = {}
    if config["input"]["bioformats"].get("enabled"):
        bf_xml = extract_ome_xml(
            path, config["input"]["bioformats"].get("showinf_executable", "showinf")
        )
        bf_metadata = parse_ome_metadata(bf_xml)

    manual_pixel = config["input"].get("pixel_size_um")
    manual_pixel_x = config["input"].get("pixel_size_x_um")
    manual_pixel_y = config["input"].get("pixel_size_y_um")
    if manual_pixel_x is None:
        manual_pixel_x = manual_pixel
    if manual_pixel_y is None:
        manual_pixel_y = manual_pixel
    if manual_pixel_x is None:
        manual_pixel_x = dpi_um
    if manual_pixel_y is None:
        manual_pixel_y = dpi_um
    fields = {
        "pixel_size_x_um": _resolve(
            "pixel_size_x_um",
            "um",
            embedded.get("pixel_size_x_um"),
            bf_metadata.get("pixel_size_x_um"),
            manual_pixel_x,
        ),
        "pixel_size_y_um": _resolve(
            "pixel_size_y_um",
            "um",
            embedded.get("pixel_size_y_um"),
            bf_metadata.get("pixel_size_y_um"),
            manual_pixel_y,
        ),
        "time_interval_s": _resolve(
            "time_interval_s",
            "s",
            embedded.get("time_interval_s"),
            bf_metadata.get("time_interval_s"),
            config["input"].get("time_interval_s"),
        ),
        "frame_times_s": _resolve(
            "frame_times_s",
            "s",
            embedded.get("frame_times_s"),
            bf_metadata.get("frame_times_s"),
            None,
        ),
        "channel_names": _resolve(
            "channel_names",
            None,
            embedded.get("channel_names"),
            bf_metadata.get("channel_names"),
            config["input"].get("channel_names"),
        ),
        "exposure_ms": _resolve(
            "exposure_ms",
            "ms",
            embedded.get("exposure_ms"),
            bf_metadata.get("exposure_ms"),
            config["input"].get("exposure_ms"),
        ),
        "gain": _resolve(
            "gain", None, None, bf_metadata.get("gain"), config["input"].get("gain")
        ),
    }
    if dpi_um is not None:
        for key in ("pixel_size_x_um", "pixel_size_y_um"):
            if fields[key].source == "manual":
                fields[key].source = "dpi"

    return ImageData(
        path=path.resolve(),
        data=canonical,
        original_axes=axes,
        original_shape=tuple(array.shape),
        original_dtype=array.dtype,
        metadata=fields,
        ome_xml=ome_xml,
        source_paths=[path.resolve()],
    )


def _natural_key(path: Path) -> list[tuple[int, int | str]]:
    parts = re.split(r"(\d+)", path.name.casefold())
    return [
        (0, int(part)) if part.isdigit() else (1, part)
        for part in parts
        if part
    ]


def resolve_tiff_sources(
    source: str | Path | Sequence[str | Path],
) -> list[Path]:
    """Resolve a TIFF, directory, or explicit sequence using natural sorting."""

    if isinstance(source, (str, Path)):
        path = Path(source)
        if path.is_dir():
            paths = [
                child
                for child in path.iterdir()
                if child.is_file() and child.suffix.casefold() in {".tif", ".tiff"}
            ]
        else:
            paths = [path]
    else:
        paths = [Path(item) for item in source]
    paths = sorted(paths, key=_natural_key)
    if not paths:
        raise MetadataError("No .tif or .tiff files were found in the selected sequence")
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        raise MetadataError(f"TIFF sequence contains missing files: {missing}")
    return paths


def read_tiff_input(
    source: str | Path | Sequence[str | Path], config: dict[str, Any]
) -> ImageData:
    """Read one TIFF or concatenate static TIFF files into a time sequence."""

    paths = resolve_tiff_sources(source)
    if len(paths) == 1:
        return read_tiff(paths[0], config)
    images = [read_tiff(path, config) for path in paths]
    first = images[0]
    expected = first.data.shape[1:]
    for image in images:
        if image.data.shape[0] != 1:
            raise MetadataError(
                f"Sequence item {image.path.name} contains {image.data.shape[0]} frames; "
                "each selected TIFF must contain exactly one frame"
            )
        if image.data.shape[1:] != expected:
            raise MetadataError(
                f"Sequence layout mismatch: {image.path.name} has canonical shape "
                f"{image.data.shape[1:]}, expected {expected}"
            )
        if image.original_dtype != first.original_dtype:
            raise MetadataError(
                f"Sequence dtype mismatch: {image.path.name} is {image.original_dtype}, "
                f"expected {first.original_dtype}"
            )
    return ImageData(
        path=first.path,
        data=np.concatenate([image.data for image in images], axis=0),
        original_axes=f"sequence({first.original_axes})",
        original_shape=(len(images),) + first.original_shape,
        original_dtype=first.original_dtype,
        metadata=first.metadata,
        ome_xml=None,
        source_paths=[image.path for image in images],
    )


def write_label_tiff(path: str | Path, labels: np.ndarray, time_interval_s: float | None) -> None:
    metadata: dict[str, Any] = {"axes": "TYX"}
    if time_interval_s is not None:
        metadata["TimeIncrement"] = float(time_interval_s)
        metadata["TimeIncrementUnit"] = "s"
    tifffile.imwrite(
        path,
        labels.astype(np.uint32, copy=False),
        ome=True,
        metadata=metadata,
        photometric="minisblack",
        compression="zlib",
    )
