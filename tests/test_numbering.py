from __future__ import annotations

import copy
import csv
from pathlib import Path

import numpy as np
import pytest
import tifffile
import yaml

from organelle_trace.config import DEFAULT_CONFIG, validate_config
from organelle_trace.exceptions import ConfigurationError
from organelle_trace.numbering import (
    auto_scale,
    cell_inventory,
    label_geometry,
    place_cell_numbers,
    scale_mask,
    text_mask,
)
from organelle_trace.pipeline import run_pipeline
from organelle_trace.tracking import track_cells


def _two_cell_movie(path: Path, frames: int = 6) -> None:
    """Two separated cells on a dark background, both moving one pixel per frame."""

    rng = np.random.default_rng(7)
    height, width = 64, 80
    yy, xx = np.indices((height, width))
    data = np.full((frames, 2, height, width), 60, dtype=np.float32)
    for t in range(frames):
        for center_y, center_x in ((20, 18 + t), (44, 58 - t)):
            cell = (yy - center_y) ** 2 + (xx - center_x) ** 2 < 7**2
            data[t, 0][cell] += 420
            spot = np.exp(-((yy - center_y) ** 2 + (xx - center_x) ** 2) / 4.0)
            data[t, 1] += 260 * (1 + t / frames) * spot
        data[t] += rng.normal(0, 2, data[t].shape)
    tifffile.imwrite(
        path,
        np.clip(data, 0, 65535).astype(np.uint16),
        ome=True,
        photometric="minisblack",
        metadata={"axes": "TCYX", "TimeIncrement": 4.0},
    )


def _two_cell_config(path: Path, output: Path, cell_number: int = 2) -> None:
    config = {
        "input": {"axes": "TCYX"},
        "channels": {"cell": 0, "organelle": 1},
        "preprocess": {
            "drift_correction": {"enabled": False},
            "background": {"method": "global_median", "sigma_px": 10},
        },
        "segmentation": {
            "backend": "threshold",
            "threshold": {"method": "otsu", "min_object_size_px": 40},
        },
        "tracking": {
            "backend": "iou",
            "max_displacement_px": 12,
            "target": {"cell_number": cell_number},
        },
        "organelle": {"mode": "whole_cell"},
        "normalization": {"baseline_frames": [0, 1]},
        "output": {"directory": str(output)},
    }
    path.write_text(yaml.safe_dump(config), encoding="utf-8")


def test_glyphs_render_as_expected_bitmaps() -> None:
    one = text_mask("1")
    assert one.shape == (7, 5)
    assert one[:, 2].all()  # the vertical stem of "1"
    two_digits = text_mask("12")
    assert two_digits.shape == (7, 11)  # 5 + gap 1 + 5
    assert not two_digits[:, 5].any()  # the inter-glyph gap stays blank


def test_scale_mask_and_auto_scale() -> None:
    mask = text_mask("9")
    assert scale_mask(mask, 1) is mask
    assert scale_mask(mask, 3).shape == (21, 15)
    assert auto_scale(48, 52) == 1
    assert auto_scale(1760, 1760) > 1


def test_label_geometry_reports_centroids_and_areas() -> None:
    labels = np.zeros((20, 30), dtype=np.uint32)
    labels[2:6, 3:9] = 4
    labels[10:14, 20:26] = 7
    geometry = label_geometry(labels)
    assert sorted(geometry) == [4, 7]
    assert geometry[4]["area_px"] == 24
    assert geometry[4]["bbox"] == (2, 3, 5, 8)
    assert 3 < geometry[4]["centroid_x"] < 9


def test_numbers_are_drawn_and_do_not_overlap() -> None:
    labels = np.zeros((40, 90), dtype=np.uint32)
    labels[8:20, 6:20] = 1
    labels[8:20, 26:40] = 2
    labels[8:20, 46:60] = 12
    image = np.zeros((40, 90, 3), dtype=np.uint8)

    placed = place_cell_numbers(image, labels, color=(255, 255, 255), scale=2)
    assert [entry["cell_number"] for entry in placed] == [1, 2, 12]
    assert image.sum() > 0

    boxes = [
        (
            entry["top"],
            entry["left"],
            entry["top"] + entry["height"],
            entry["left"] + entry["width"],
        )
        for entry in placed
    ]
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            assert (
                first[2] <= second[0]
                or second[2] <= first[0]
                or first[3] <= second[1]
                or second[3] <= first[1]
            )


def test_cell_inventory_marks_the_quantified_cell() -> None:
    rows = [
        {"track_id": 1, "frame": 0, "area_px": 100},
        {"track_id": 1, "frame": 1, "area_px": 120},
        {"track_id": 2, "frame": 0, "area_px": 80},
    ]
    inventory = cell_inventory(rows, selected_track_id=2)
    assert [entry["cell_number"] for entry in inventory] == [1, 2]
    assert inventory[0]["frames"] == 2
    assert inventory[0]["selected"] == "no"
    assert inventory[1]["selected"] == "yes"
    assert inventory[1]["mean_area_px"] == pytest.approx(80.0)


def test_target_can_be_chosen_by_cell_number() -> None:
    labels = np.zeros((2, 40, 40), dtype=np.uint32)
    labels[:, 5:12, 5:12] = 1
    labels[:, 25:32, 25:32] = 1
    labels[1, 25:32, 25:32] = 2

    config = copy.deepcopy(DEFAULT_CONFIG)
    config["tracking"]["target"] = {"cell_number": 2}
    result = track_cells(labels, config)
    assert result.selected_track_id == 2

    config["tracking"]["target"] = {"cell_number": 99}
    with pytest.raises(ConfigurationError, match="available cell numbers"):
        track_cells(labels, config)


def test_invalid_cell_number_settings_are_rejected() -> None:
    bad_color = copy.deepcopy(DEFAULT_CONFIG)
    bad_color["output"]["cell_numbers"]["color"] = [0, 0]
    with pytest.raises(ConfigurationError, match="color"):
        validate_config(bad_color)

    bad_scale = copy.deepcopy(DEFAULT_CONFIG)
    bad_scale["output"]["cell_numbers"]["scale"] = 0
    with pytest.raises(ConfigurationError, match="scale"):
        validate_config(bad_scale)

    bad_target = copy.deepcopy(DEFAULT_CONFIG)
    bad_target["tracking"]["target"]["cell_number"] = 0
    with pytest.raises(ConfigurationError, match="positive integer"):
        validate_config(bad_target)


def test_pipeline_numbers_cells_and_writes_inventory(tmp_path: Path) -> None:
    movie = tmp_path / "two-cells.ome.tif"
    config_path = tmp_path / "two-cells.yaml"
    output = tmp_path / "results"
    _two_cell_movie(movie)
    _two_cell_config(config_path, output)

    run_pipeline(movie, config_path)

    assert (output / "cells.csv").exists()
    with (output / "cells.csv").open(newline="", encoding="utf-8") as handle:
        inventory = list(csv.DictReader(handle))
    assert [int(row["cell_number"]) for row in inventory] == [1, 2]
    assert [row["selected"] for row in inventory] == ["no", "yes"]

    overlay = tifffile.imread(output / "overlay.ome.tif")
    assert overlay.shape == (6, 64, 80, 3)
    # The selected cell (number 2, lower right) is numbered. Cell 1 is not,
    # unless every cell was requested.
    frame0 = overlay[0]
    yellow = (frame0[:, :, 0] > 200) & (frame0[:, :, 1] > 180) & (frame0[:, :, 2] < 90)
    assert yellow[:, 40:].sum() > 10
    assert yellow[:, :40].sum() == 0

    report = (output / "report.html").read_text(encoding="utf-8")
    assert "Cell numbers" in report
    assert "cells.csv" in report
    assert (output / "overlay_frame0.png").read_bytes().startswith(b"\x89PNG")
