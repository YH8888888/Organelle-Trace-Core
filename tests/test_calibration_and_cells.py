from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pytest
import tifffile
import yaml

import organelle_trace
from organelle_trace.config import DEFAULT_CONFIG, load_config
from organelle_trace.dinov3_setup import main as dinov3_main
from organelle_trace.gui import (
    build_analysis_config,
    resolve_gui_input,
    target_point_warning,
)
from organelle_trace.io import UM_PER_INCH, calibration_from_dpi, read_tiff
from organelle_trace.model_manager import display_choices, name_for_display
from organelle_trace.normalization import resolve_baseline_frames
from organelle_trace.pipeline import run_pipeline


def test_package_version_is_0_3_0() -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    assert organelle_trace.__version__ == "0.3.0"
    assert 'version = "0.3.0"' in pyproject.read_text(encoding="utf-8")


def test_gaussian_sigma_defaults_to_60(tmp_path: Path) -> None:
    assert DEFAULT_CONFIG["preprocess"]["background"]["sigma_px"] == 60.0
    path = tmp_path / "config.yaml"
    path.write_text(
        yaml.safe_dump({"preprocess": {"background": {"method": "gaussian"}}}),
        encoding="utf-8",
    )
    loaded = load_config(path)
    assert loaded["preprocess"]["background"]["sigma_px"] == 60.0


def test_dpi_conversion_and_precedence() -> None:
    microns, note = calibration_from_dpi({"input": {"dpi": 300}})
    assert microns == pytest.approx(UM_PER_INCH / 300)
    assert note is not None and "25400/DPI" in note

    ignored, precedence = calibration_from_dpi(
        {"input": {"dpi": 300, "pixel_size_um": 0.1}}
    )
    assert ignored is None
    assert precedence is not None and "takes precedence" in precedence
    assert "pixel_size_um" in precedence

    assert calibration_from_dpi({"input": {}}) == (None, None)


def _config(tmp_path: Path, name: str, payload: dict) -> dict:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return load_config(path)


def test_read_tiff_uses_dpi_when_pixel_size_is_absent(tmp_path: Path, capsys) -> None:
    path = tmp_path / "plain.tif"
    tifffile.imwrite(path, np.zeros((4, 4), dtype=np.uint8))
    image = read_tiff(path, _config(tmp_path, "dpi.yaml", {"input": {"axes": "YX", "dpi": 254}}))
    assert image.metadata["pixel_size_x_um"].value == pytest.approx(100.0)
    assert image.metadata["pixel_size_x_um"].source == "dpi"
    assert "25400/DPI" in capsys.readouterr().out

    image = read_tiff(
        path,
        _config(
            tmp_path,
            "both.yaml",
            {"input": {"axes": "YX", "dpi": 254, "pixel_size_um": 0.2}},
        ),
    )
    assert image.metadata["pixel_size_x_um"].value == pytest.approx(0.2)
    assert image.metadata["pixel_size_x_um"].source == "manual"
    assert "takes precedence" in capsys.readouterr().out


def _blob_movie(path: Path) -> None:
    frame = np.full((32, 32), 10, dtype=np.uint16)
    frame[8:20, 8:20] = 400
    tifffile.imwrite(path, frame[None], metadata={"axes": "TYX"})


def test_cells_by_frame_columns_and_empty_area_without_calibration(tmp_path: Path) -> None:
    movie = tmp_path / "blob.tif"
    _blob_movie(movie)
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "input": {"axes": "TYX"},
                "channels": {"cell": 0, "organelle": 0},
                "preprocess": {"background": {"method": "none"}},
                "segmentation": {
                    "backend": "threshold",
                    "threshold": {"min_object_size_px": 10},
                },
                "normalization": {"baseline_frames": [0, 1, 2, 3, 4]},
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "out"
    run_pipeline(movie, config_path, output)
    with (output / "cells_by_frame.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows
    required = {
        "cell_number",
        "frame",
        "area_px",
        "area_um2",
        "centroid_x",
        "centroid_y",
        "is_target",
        "raw_mean",
    }
    assert required.issubset(rows[0])
    assert rows[0]["area_um2"] == ""
    assert rows[0]["is_target"] == "True"
    assert int(rows[0]["area_px"]) > 0
    assert rows[0]["raw_mean"] != ""
    provenance = yaml.safe_load((output / "provenance.json").read_text(encoding="utf-8"))
    # A one-frame movie cannot use every frame, including the old 0..4 default, as baseline.
    assert provenance["baseline_frames"] is None


def test_dpi_fills_area_um2(tmp_path: Path) -> None:
    movie = tmp_path / "blob.tif"
    _blob_movie(movie)
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "input": {"axes": "TYX", "dpi": 254},
                "channels": {"cell": 0, "organelle": 0},
                "preprocess": {"background": {"method": "none"}},
                "segmentation": {
                    "backend": "threshold",
                    "threshold": {"min_object_size_px": 10},
                },
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "dpi"
    run_pipeline(movie, config_path, output)
    with (output / "cells_by_frame.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    area_px = int(row["area_px"])
    # 254 DPI -> 100 µm/px, so µm² = px * 100 * 100.
    assert float(row["area_um2"]) == pytest.approx(area_px * 100.0 * 100.0)


def test_baseline_never_covers_every_frame() -> None:
    config = {"normalization": {"baseline_frames": [0, 1, 2, 3, 4]}}
    notes = resolve_baseline_frames(config, n_frames=2)
    assert config["normalization"]["baseline_frames"] == [0]
    assert any("outside" in note for note in notes)
    assert any("every frame" in note for note in notes)


def test_dinov3_help_does_not_install(monkeypatch, capsys) -> None:
    def fail_install(*_args, **_kwargs):
        raise AssertionError("help must not install dinov3")

    monkeypatch.setattr("organelle_trace.dinov3_setup.install_dinov3", fail_install)
    with pytest.raises(SystemExit) as exc:
        dinov3_main(["--help"])
    assert exc.value.code == 0
    assert "usage" in capsys.readouterr().out.lower()


def test_model_dropdown_labels_are_unique() -> None:
    labels = display_choices()
    assert len(labels) == len(set(labels)) == 4
    assert sum("Cellpose-SAM v2" in label for label in labels) == 1
    assert name_for_display("cpsam_v2 — Cellpose-SAM v2") == "cpsam_v2"


def test_blank_image_is_rejected_before_any_output(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Choose a TIFF"):
        resolve_gui_input("", [])
    with pytest.raises(ValueError, match="not a folder"):
        resolve_gui_input(str(tmp_path), [])
    image = tmp_path / "one.tif"
    image.write_bytes(b"not-read")
    assert resolve_gui_input("", [image]) == image


def test_gui_sigma_and_dpi_and_background_click() -> None:
    config = build_analysis_config(
        {
            "axes": "YXC",
            "pixel_size_um": "",
            "dpi": "300",
            "time_interval_s": "",
            "cell_channel": "2",
            "organelle_channel": "2",
            "segmentation_backend": "cellpose",
            "organelle_mode": "whole_cell",
            "background_method": "gaussian",
            "background_sigma_px": "60",
            "background_radius_px": "150",
            "output_directory": "results",
            "target_x": "",
            "target_y": "",
            "baseline_frames": "0",
            "imported_labels_path": "",
            "imported_labels_axes": "TYX",
            "cellpose_model": "cpsam_v2 — Cellpose-SAM v2",
        }
    )
    assert config["preprocess"]["background"]["sigma_px"] == 60
    assert config["input"]["dpi"] == 300
    assert config["input"]["pixel_size_um"] is None
    assert config["normalization"]["baseline_frames"] == [0]
    assert config["segmentation"]["cellpose"]["model"] == "cpsam_v2"

    frame = np.zeros((20, 20), dtype=float)
    frame[2:8, 2:8] = 100
    assert target_point_warning(frame, 0, 0) is not None
    assert target_point_warning(frame, 4, 4) is None
