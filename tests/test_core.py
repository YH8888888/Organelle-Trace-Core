from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import tifffile
import yaml

from organelle_trace.io import read_tiff, read_tiff_input, resolve_tiff_sources
from organelle_trace.gui import (
    build_analysis_config,
    grayscale_png,
    suggest_axes,
    suggest_signal_channel,
)
from organelle_trace.pipeline import run_pipeline
from organelle_trace.preprocess import estimate_translation, preprocess
from organelle_trace.segmentation import otsu_threshold, segment_cells


def _write_movie(path: Path) -> None:
    rng = np.random.default_rng(3)
    data = np.full((8, 2, 48, 52), 80, dtype=np.float32)
    yy, xx = np.indices((48, 52))
    for t in range(8):
        cy, cx = 24, 18 + t
        cell = (yy - cy) ** 2 + (xx - cx) ** 2 < 8**2
        data[t, 0][cell] += 500
        spot = np.exp(-((yy - cy) ** 2 + (xx - cx) ** 2) / 4.0)
        data[t, 1] += 300 * (1 + t / 7) * spot
        data[t] += rng.normal(0, 3, data[t].shape)
    tifffile.imwrite(
        path,
        np.clip(data, 0, 65535).astype(np.uint16),
        ome=True,
        photometric="minisblack",
        metadata={
            "axes": "TCYX",
            "PhysicalSizeX": 0.7,
            "PhysicalSizeY": 0.7,
            "TimeIncrement": 5.0,
            "Channel": {"Name": ["cell", "organelle"]},
        },
    )


def _write_config(path: Path, output: Path) -> None:
    config = {
        "input": {"axes": "TCYX", "pixel_size_um": 0.8},
        "channels": {"cell": 0, "organelle": 1},
        "preprocess": {
            "drift_correction": {"enabled": False},
            "background": {"method": "global_median", "sigma_px": 10},
        },
        "segmentation": {
            "backend": "threshold",
            "threshold": {
                "method": "otsu",
                "min_object_size_px": 40,
                "fill_holes": True,
            },
        },
        "tracking": {
            "backend": "iou",
            "min_iou": 0.05,
            "max_displacement_px": 10,
            "target": {"initial_point_xy": [18, 24]},
        },
        "organelle": {"mode": "whole_cell"},
        "normalization": {"baseline_frames": [0, 1], "baseline_statistic": "median"},
        "output": {"directory": str(output)},
    }
    path.write_text(yaml.safe_dump(config), encoding="utf-8")


def test_otsu_separates_two_modes() -> None:
    image = np.concatenate([np.zeros(1000), np.full(1000, 10.0)])
    threshold = otsu_threshold(image)
    assert 0 <= threshold < 10


def test_translation_direction() -> None:
    reference = np.zeros((32, 32), dtype=float)
    reference[10:14, 12:16] = 1
    moving = np.roll(reference, shift=(3, -2), axis=(0, 1))
    assert estimate_translation(reference, moving) == (-3.0, 2.0)


def test_gui_config_builder() -> None:
    config = build_analysis_config(
        {
            "axes": "tcyx",
            "pixel_size_um": "0.4",
            "time_interval_s": "10",
            "cell_channel": "0",
            "organelle_channel": "1",
            "segmentation_backend": "threshold",
            "organelle_mode": "spots",
            "output_directory": "results",
            "target_x": "12",
            "target_y": "13",
            "baseline_frames": "0, 1, 2",
            "imported_labels_path": "",
            "imported_labels_axes": "TYX",
        }
    )
    assert config["input"]["axes"] == "TCYX"
    assert config["tracking"]["target"]["initial_point_xy"] == [12, 13]
    assert config["normalization"]["baseline_frames"] == [0, 1, 2]
    assert grayscale_png(np.zeros((3, 4), dtype=np.uint8)).startswith(
        b"\x89PNG\r\n\x1a\n"
    )


def test_gui_detects_static_and_rgb_axes(tmp_path: Path) -> None:
    assert suggest_axes((508, 508), "YX") == "YX"
    assert suggest_axes((508, 508, 3), "YXS") == "YXC"
    assert suggest_axes((508, 508, 1), "QYX") == "YXC"
    assert suggest_axes((12, 508, 508), "QYX") == "TYX"

    rgb = np.zeros((24, 30, 3), dtype=np.uint16)
    rgb[5:20, 8:25, 2] = np.arange(17, dtype=np.uint16)[None, :] * 100
    path = tmp_path / "blue-static.tif"
    tifffile.imwrite(path, rgb, photometric="rgb")
    assert suggest_signal_channel(path, "YXC") == 2


def test_static_tiff_sequence_uses_natural_order(tmp_path: Path) -> None:
    for name, value in (("frame10.tif", 10), ("frame2.tif", 2), ("frame1.tif", 1)):
        tifffile.imwrite(
            tmp_path / name,
            np.full((20, 24), value, dtype=np.uint16),
            photometric="minisblack",
        )
    ordered = resolve_tiff_sources(tmp_path)
    assert [path.name for path in ordered] == ["frame1.tif", "frame2.tif", "frame10.tif"]

    config_path = tmp_path / "sequence.yaml"
    config_path.write_text(
        yaml.safe_dump({"input": {"axes": "YX", "time_interval_s": 3.0}}),
        encoding="utf-8",
    )
    from organelle_trace.config import load_config

    image = read_tiff_input(ordered, load_config(config_path))
    assert image.data.shape == (3, 1, 1, 20, 24)
    assert image.data[:, 0, 0, 0, 0].tolist() == [1, 2, 10]
    assert len(image.source_paths) == 3


def test_static_tiff_directory_runs_as_movie(tmp_path: Path) -> None:
    frames = tmp_path / "frames"
    frames.mkdir()
    yy, xx = np.indices((48, 52))
    for name, center_x in (("frame10.tif", 20), ("frame2.tif", 19), ("frame1.tif", 18)):
        data = np.full((48, 52), 80, dtype=np.uint16)
        data[(yy - 24) ** 2 + (xx - center_x) ** 2 < 8**2] = 700
        tifffile.imwrite(frames / name, data, photometric="minisblack")

    output = tmp_path / "sequence_results"
    config_path = tmp_path / "sequence_run.yaml"
    config = {
        "input": {"axes": "YX", "time_interval_s": 2.0},
        "channels": {"cell": 0, "organelle": 0},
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
            "target": {"initial_point_xy": [18, 24]},
        },
        "organelle": {"mode": "whole_cell"},
        "normalization": {"baseline_frames": [0, 1]},
        "output": {"directory": str(output)},
    }
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    run_pipeline(frames, config_path)

    with (output / "input_sequence.csv").open(newline="", encoding="utf-8") as handle:
        manifest = list(csv.DictReader(handle))
    assert [row["filename"] for row in manifest] == [
        "frame1.tif",
        "frame2.tif",
        "frame10.tif",
    ]
    assert tifffile.imread(output / "overlay.ome.tif").shape == (3, 48, 52, 3)


def test_large_rolling_ball_does_not_impress_rings_on_a_smooth_field() -> None:
    """A broad illumination bowl must not come back as concentric ripples."""

    from organelle_trace.preprocess import _rolling_ball_frame

    size = 360
    yy, xx = np.indices((size, size))
    bowl = 30.0 + 90.0 * np.exp(-((yy - 180) ** 2 + (xx - 180) ** 2) / (2 * 130.0**2))
    background = _rolling_ball_frame(bowl.astype(np.float32), 90)
    residual = np.maximum(bowl - background, 0)
    radius = np.hypot(yy - 180, xx - 180)
    profile = [
        float(residual[(radius >= rad) & (radius < rad + 4)].mean())
        for rad in range(10, 160, 4)
    ]
    differences = np.diff(profile)
    ripples = int(np.sum(differences[1:] * differences[:-1] < 0))
    assert ripples < 3
    assert max(profile) < 30.0


def test_rolling_ball_rejects_smooth_ring_background(tmp_path: Path) -> None:
    size = 160
    yy, xx = np.indices((size, size))
    radius = np.hypot(yy - size / 2, xx - size / 2)
    ring_background = 100 + 45 * np.exp(-((radius - 55) / 12) ** 2) + 0.12 * xx
    cell = radius < 11
    raw = ring_background + cell * 180
    image_path = tmp_path / "ring-background.tif"
    tifffile.imwrite(image_path, raw.astype(np.float32), photometric="minisblack")
    config_path = tmp_path / "ring.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "input": {"axes": "YX"},
                "channels": {"cell": 0, "organelle": 0},
                "preprocess": {
                    "background": {"method": "rolling_ball", "radius_px": 16},
                    "segmentation_gaussian_sigma_px": 1.0,
                },
                "segmentation": {
                    "backend": "threshold",
                    "threshold": {
                        "method": "otsu",
                        "min_object_size_px": 50,
                        "fill_holes": True,
                        "max_hole_size_px": 100,
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    from organelle_trace.config import load_config

    config = load_config(config_path)
    prepared = preprocess(read_tiff(image_path, config), config)
    labels = segment_cells(prepared, config)
    cell_label = int(labels[0, size // 2, size // 2])
    assert cell_label > 0
    selected = labels[0] == cell_label
    assert 300 < int(selected.sum()) < 500
    assert not np.any(selected & (np.abs(radius - 55) < 10))


def test_end_to_end_and_metadata_conflict(tmp_path: Path) -> None:
    movie = tmp_path / "movie.ome.tif"
    config = tmp_path / "analysis.yaml"
    output = tmp_path / "results"
    _write_movie(movie)
    _write_config(config, output)

    loaded_config = yaml.safe_load(config.read_text(encoding="utf-8"))
    from organelle_trace.config import load_config

    image = read_tiff(movie, load_config(config))
    pixel = image.metadata["pixel_size_x_um"]
    assert pixel.value == 0.8
    assert pixel.source == "manual"
    assert pixel.conflicts

    result = run_pipeline(movie, config)
    assert result == output.resolve()
    expected = {
        "metadata.json",
        "provenance.json",
        "preprocess.json",
        "resolved_config.yaml",
        "tracks.csv",
        "cells.csv",
        "measurements.csv",
        "qc.csv",
        "cell_labels.ome.tif",
        "organelle_labels.ome.tif",
        "overlay.ome.tif",
        "overlay_frame0.png",
        "overlay_last_frame.png",
        "background_model_frame0.ome.tif",
        "background_corrected_frame0.ome.tif",
        "segmentation_input_frame0.ome.tif",
        "report.html",
    }
    assert expected.issubset({entry.name for entry in output.iterdir()})
    with (output / "measurements.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 8
    assert {int(row["track_id"]) for row in rows} == {1}
    assert rows[0]["delta_f_over_f0"] != ""
    assert "metadata_conflict" in rows[0]["qc_flags"]
    corrected = [float(row["background_corrected_sum"]) for row in rows]
    assert corrected[-1] > corrected[0]
    overlay = tifffile.imread(output / "overlay.ome.tif")
    assert overlay.shape == (8, 48, 52, 3)
    assert (output / "overlay_frame0.png").read_bytes().startswith(b"\x89PNG")
    assert (output / "overlay_last_frame.png").read_bytes().startswith(b"\x89PNG")
    assert "overlay.ome.tif" in (output / "report.html").read_text(encoding="utf-8")
