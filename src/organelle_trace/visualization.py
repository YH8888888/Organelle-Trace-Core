from __future__ import annotations

import binascii
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np
import tifffile
from scipy import ndimage as ndi

from .data import PreprocessResult, QuantificationResult, TrackingResult
from .numbering import place_cell_numbers


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", binascii.crc32(kind + payload) & 0xFFFFFFFF)
    )


def rgb_png(array: np.ndarray) -> bytes:
    pixels = np.ascontiguousarray(array, dtype=np.uint8)
    if pixels.ndim != 3 or pixels.shape[2] != 3:
        raise ValueError("RGB PNG input must have shape YX3")
    height, width, _ = pixels.shape
    scanlines = b"".join(b"\x00" + pixels[row].tobytes() for row in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(scanlines, level=6))
        + _png_chunk(b"IEND", b"")
    )


def _display_uint8(frames: np.ndarray) -> np.ndarray:
    finite = frames[np.isfinite(frames)]
    if not finite.size:
        return np.zeros(frames.shape, dtype=np.uint8)
    if finite.size > 1_000_000:
        finite = finite[:: max(1, finite.size // 1_000_000)]
    low, high = np.percentile(finite, [0.1, 99.95])
    if not np.isfinite(high - low) or high <= low:
        low, high = float(np.min(finite)), float(np.max(finite))
    scaled = np.clip((frames - low) / max(float(high - low), 1e-9), 0, 1)
    return np.uint8(np.power(scaled, 0.65) * 255)


def _draw_line(
    image: np.ndarray,
    start_yx: tuple[float, float],
    end_yx: tuple[float, float],
    color: tuple[int, int, int],
    width: int = 1,
) -> None:
    y0, x0 = start_yx
    y1, x1 = end_yx
    count = max(2, int(np.ceil(max(abs(y1 - y0), abs(x1 - x0)))) + 1)
    ys = np.rint(np.linspace(y0, y1, count)).astype(int)
    xs = np.rint(np.linspace(x0, x1, count)).astype(int)
    for offset_y in range(-width, width + 1):
        for offset_x in range(-width, width + 1):
            yy = ys + offset_y
            xx = xs + offset_x
            valid = (
                (yy >= 0)
                & (yy < image.shape[0])
                & (xx >= 0)
                & (xx < image.shape[1])
            )
            image[yy[valid], xx[valid]] = color


def _cell_number_settings(config: dict[str, Any]) -> dict[str, Any]:
    """Resolve the cell-numbering options, tolerating a partial config."""

    raw = config.get("output", {}).get("cell_numbers", {})
    raw = raw if isinstance(raw, dict) else {}
    color = raw.get("color") or (255, 255, 255)
    if isinstance(color, (list, tuple)) and len(color) == 3:
        color = tuple(int(max(0, min(255, int(component)))) for component in color)
    else:
        color = (255, 255, 255)
    scale = raw.get("scale")
    return {
        "enabled": bool(raw.get("enabled", True)),
        "color": color,
        "scale": int(scale) if scale else None,
        "show_all_cell_boundaries": bool(raw.get("show_all_cell_boundaries", True)),
    }


def build_overlay(
    preprocessed: PreprocessResult,
    tracking: TrackingResult,
    quantified: QuantificationResult,
    config: dict[str, Any],
) -> np.ndarray:
    """Create display-only RGB frames with masks, cell numbers and history.

    Every tracked cell is numbered with its stable ``track_id`` so a number read
    on one frame keeps referring to the same cell on any other frame.
    """

    channel = int(config["channels"]["organelle"])
    numbering = _cell_number_settings(config)
    # The overlay shows the same background-corrected intensity branch used by
    # organelle detection. Raw registered pixels remain untouched elsewhere.
    base = _display_uint8(np.maximum(preprocessed.measurement[:, channel, 0], 0.0))
    overlay = np.repeat(base[..., None], 3, axis=-1)
    selected = tracking.selected_track_id
    rows = [
        row
        for row in tracking.rows
        if selected is None or int(row["track_id"]) == int(selected)
    ]
    centers = {
        int(row["frame"]): (float(row["centroid_y"]), float(row["centroid_x"]))
        for row in rows
    }
    history: list[tuple[float, float]] = []

    for frame in range(overlay.shape[0]):
        rgb = overlay[frame]
        organelles = quantified.organelle_labels[frame] > 0
        if np.any(organelles):
            original = rgb[organelles].astype(np.float32)
            magenta = np.asarray([255, 35, 210], dtype=np.float32)
            rgb[organelles] = np.uint8(0.4 * original + 0.6 * magenta)

        labels_frame = tracking.tracked_labels[frame]
        if selected is None:
            cell_mask = labels_frame > 0
        else:
            cell_mask = labels_frame == int(selected)

        if (
            numbering["enabled"]
            and numbering["show_all_cell_boundaries"]
            and selected is not None
        ):
            # Grey erosion keeps a 1 px edge between two touching cells, which a
            # binary erosion of the union would erase.
            eroded = ndi.grey_erosion(labels_frame, size=3)
            every_cell = (labels_frame > 0) & (eroded != labels_frame)
            rgb[every_cell] = (110, 110, 110)

        boundary = cell_mask & ~ndi.binary_erosion(cell_mask)
        rgb[boundary] = (0, 255, 255)

        if frame in centers:
            history.append(centers[frame])
        for start, end in zip(history, history[1:]):
            _draw_line(rgb, start, end, (255, 230, 0), width=1)
        if history:
            y, x = history[-1]
            _draw_line(rgb, (y, x - 5), (y, x + 5), (255, 230, 0), width=1)
            _draw_line(rgb, (y - 5, x), (y + 5, x), (255, 230, 0), width=1)

        # Numbers go on last so the trajectory never cuts through a digit.
        if numbering["enabled"]:
            place_cell_numbers(
                rgb,
                labels_frame,
                color=numbering["color"],
                scale=numbering["scale"],
            )
    return overlay


def write_preprocess_diagnostics(
    output: Path,
    preprocessed: PreprocessResult,
    config: dict[str, Any],
) -> tuple[Path, Path, Path]:
    """Write first-frame float diagnostics for background-separation review."""

    organelle_channel = int(config["channels"]["organelle"])
    products = (
        (
            output / "background_model_frame0.ome.tif",
            preprocessed.background[0, organelle_channel, 0],
        ),
        (
            output / "background_corrected_frame0.ome.tif",
            preprocessed.measurement[0, organelle_channel, 0],
        ),
        (
            output / "segmentation_input_frame0.ome.tif",
            preprocessed.segmentation_view[0],
        ),
    )
    for path, array in products:
        tifffile.imwrite(
            path,
            np.asarray(array, dtype=np.float32),
            ome=True,
            photometric="minisblack",
            metadata={"axes": "YX"},
            compression="zlib",
        )
    return tuple(path for path, _ in products)  # type: ignore[return-value]


def write_overlay_outputs(
    output: Path,
    preprocessed: PreprocessResult,
    tracking: TrackingResult,
    quantified: QuantificationResult,
    config: dict[str, Any],
    time_interval_s: float | None,
) -> tuple[Path, Path, Path]:
    overlay = build_overlay(preprocessed, tracking, quantified, config)
    movie_path = output / "overlay.ome.tif"
    metadata: dict[str, Any] = {"axes": "TYXS"}
    if time_interval_s is not None:
        metadata["TimeIncrement"] = float(time_interval_s)
        metadata["TimeIncrementUnit"] = "s"
    tifffile.imwrite(
        movie_path,
        overlay,
        ome=True,
        photometric="rgb",
        metadata=metadata,
        compression="zlib",
    )
    preview_path = output / "overlay_frame0.png"
    preview_path.write_bytes(rgb_png(overlay[0]))
    track_preview_path = output / "overlay_last_frame.png"
    track_preview_path.write_bytes(rgb_png(overlay[-1]))
    return movie_path, preview_path, track_preview_path
