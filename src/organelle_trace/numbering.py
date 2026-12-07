"""Cell numbering: stable per-cell numbers drawn without extra dependencies.

The pipeline already assigns every tracked cell a stable ``track_id``. That id
is the cell number used here: it does not change between frames, so a number on
frame 0 still refers to the same cell on the last frame.

Text is rendered with a 5x7 bitmap font so the package keeps its minimal
dependency set (numpy, scipy, tifffile). Numbers are drawn with a contrasting
outline so they stay readable over both dark background and bright cells.
"""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np
from scipy import ndimage as ndi

GLYPH_WIDTH = 5
GLYPH_HEIGHT = 7
GLYPH_GAP = 1

# One string per row, "1" marks ink. Only digits are needed for cell numbers.
_GLYPHS: dict[str, tuple[str, ...]] = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
}


def glyph_mask(character: str) -> np.ndarray:
    """Return a boolean 7x5 bitmap for one digit."""

    rows = _GLYPHS.get(character)
    if rows is None:
        raise ValueError(f"No glyph for character {character!r}; digits only")
    return np.asarray([[cell == "1" for cell in row] for row in rows], dtype=bool)


def text_mask(text: str) -> np.ndarray:
    """Render digits into a boolean bitmap of shape (GLYPH_HEIGHT, width)."""

    characters = [character for character in str(text) if character in _GLYPHS]
    if not characters:
        return np.zeros((GLYPH_HEIGHT, 0), dtype=bool)
    width = len(characters) * GLYPH_WIDTH + (len(characters) - 1) * GLYPH_GAP
    mask = np.zeros((GLYPH_HEIGHT, width), dtype=bool)
    offset = 0
    for character in characters:
        mask[:, offset : offset + GLYPH_WIDTH] = glyph_mask(character)
        offset += GLYPH_WIDTH + GLYPH_GAP
    return mask


def scale_mask(mask: np.ndarray, scale: int) -> np.ndarray:
    """Nearest-neighbour upscale so numbers stay legible on large images."""

    scale = int(scale)
    if scale < 1:
        raise ValueError("scale must be >= 1")
    if scale == 1:
        return mask
    return np.repeat(np.repeat(mask, scale, axis=0), scale, axis=1)


def auto_scale(image_height: int, image_width: int) -> int:
    """Pick a readable scale from the image size (1 for small test images)."""

    return int(np.clip(min(image_height, image_width) // 200, 1, 6))


def _blit(
    image: np.ndarray,
    mask: np.ndarray,
    top: int,
    left: int,
    color: tuple[int, int, int],
) -> int:
    height, width = mask.shape
    if height == 0 or width == 0:
        return 0
    image_height, image_width = image.shape[:2]
    y0, x0 = max(0, top), max(0, left)
    y1, x1 = min(image_height, top + height), min(image_width, left + width)
    if y1 <= y0 or x1 <= x0:
        return 0
    patch = mask[y0 - top : y1 - top, x0 - left : x1 - left]
    target = image[y0:y1, x0:x1]
    target[patch] = color
    return int(np.count_nonzero(patch))


def draw_text(
    image: np.ndarray,
    text: str,
    top_left_yx: tuple[int, int],
    color: tuple[int, int, int] = (255, 255, 255),
    *,
    outline: tuple[int, int, int] | None = (0, 0, 0),
    scale: int = 1,
) -> int:
    """Draw ``text`` into an RGB image in place; returns the number of pixels set."""

    mask = scale_mask(text_mask(text), scale)
    top, left = int(top_left_yx[0]), int(top_left_yx[1])
    painted = 0
    if outline is not None:
        painted += _blit(image, ndi.binary_dilation(mask), top, left, outline)
    painted += _blit(image, mask, top, left, color)
    return painted


def _boxes_overlap(
    a: tuple[int, int, int, int],
    b: tuple[int, int, int, int],
    margin: int = 0,
) -> bool:
    ay0, ax0, ay1, ax1 = a
    by0, bx0, by1, bx1 = b
    return not (
        ax1 + margin <= bx0
        or bx1 + margin <= ax0
        or ay1 + margin <= by0
        or by1 + margin <= ay0
    )


def label_geometry(labels: np.ndarray) -> dict[int, dict[str, Any]]:
    """Return centroid, area and bounding box for every non-zero label."""

    geometry: dict[int, dict[str, Any]] = {}
    for label_id in np.unique(labels):
        label_id = int(label_id)
        if label_id == 0:
            continue
        mask = labels == label_id
        coordinates = np.argwhere(mask)
        if coordinates.size == 0:
            continue
        ys = coordinates[:, 0]
        xs = coordinates[:, 1]
        geometry[label_id] = {
            "area_px": int(mask.sum()),
            "centroid_y": float(ys.mean()),
            "centroid_x": float(xs.mean()),
            "bbox": (int(ys.min()), int(xs.min()), int(ys.max()), int(xs.max())),
        }
    return geometry


def place_cell_numbers(
    image: np.ndarray,
    labels: np.ndarray,
    *,
    color: tuple[int, int, int] = (255, 255, 255),
    outline: tuple[int, int, int] | None = (0, 0, 0),
    scale: int | None = None,
    geometry: dict[int, dict[str, Any]] | None = None,
    margin_px: int = 4,
) -> list[dict[str, Any]]:
    """Draw one number per labelled cell and return where each number landed.

    Placement starts just above the cell bounding box and falls back to below,
    right and left so neighbouring numbers do not overlap. ``labels`` must use
    the cell number (track id) as its pixel value.
    """

    geometry = geometry if geometry is not None else label_geometry(labels)
    if not geometry:
        return []
    scale = auto_scale(*image.shape[:2]) if scale is None else int(scale)
    image_height, image_width = image.shape[:2]
    placed: list[dict[str, Any]] = []
    occupied: list[tuple[int, int, int, int]] = []

    for cell_number in sorted(geometry):
        info = geometry[cell_number]
        mask = scale_mask(text_mask(str(cell_number)), scale)
        height, width = mask.shape
        y0, x0, y1, x1 = info["bbox"]
        center_x = int(round(info["centroid_x"] - width / 2))
        candidates = (
            (y0 - height - 2, center_x),
            (y1 + 3, center_x),
            (int(round(info["centroid_y"])) - height // 2, x1 + 3),
            (int(round(info["centroid_y"])) - height // 2, x0 - width - 3),
        )
        chosen = None
        for top, left in candidates:
            left = min(max(left, 0), max(image_width - width, 0))
            top = min(max(top, 0), max(image_height - height, 0))
            box = (top, left, top + height, left + width)
            if not any(_boxes_overlap(box, other, margin_px) for other in occupied):
                chosen = (top, left)
                break
        if chosen is None:
            chosen = candidates[0]
            chosen = (
                min(max(int(chosen[0]), 0), max(image_height - height, 0)),
                min(max(int(chosen[1]), 0), max(image_width - width, 0)),
            )
        top, left = chosen
        box = (top, left, top + height, left + width)
        occupied.append(box)
        painted = draw_text(
            image, str(cell_number), (top, left), color, outline=outline, scale=scale
        )
        placed.append(
            {
                "cell_number": int(cell_number),
                "top": top,
                "left": left,
                "width": width,
                "height": height,
                "pixels": painted,
            }
        )
    return placed


def cell_inventory(
    rows: Iterable[dict[str, Any]], selected_track_id: int | None
) -> list[dict[str, Any]]:
    """Summarise every tracked cell for ``cells.csv`` and the HTML report."""

    summary: dict[int, dict[str, Any]] = {}
    for row in rows:
        cell_number = int(row["track_id"])
        entry = summary.get(cell_number)
        if entry is None:
            entry = {
                "cell_number": cell_number,
                "first_frame": int(row["frame"]),
                "last_frame": int(row["frame"]),
                "frames": 0,
                "area_px_sum": 0,
                "selected": "yes"
                if selected_track_id is not None
                and cell_number == int(selected_track_id)
                else "no",
            }
            summary[cell_number] = entry
        entry["frames"] += 1
        entry["first_frame"] = min(entry["first_frame"], int(row["frame"]))
        entry["last_frame"] = max(entry["last_frame"], int(row["frame"]))
        entry["area_px_sum"] += int(row["area_px"])
    inventory = []
    for cell_number in sorted(summary):
        entry = summary[cell_number]
        entry["mean_area_px"] = entry["area_px_sum"] / max(entry["frames"], 1)
        inventory.append(entry)
    return inventory
