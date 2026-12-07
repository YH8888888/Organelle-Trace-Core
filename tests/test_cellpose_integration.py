from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile

from organelle_trace.exceptions import ModelNotFoundError
from organelle_trace.pipeline import run_pipeline

WEIGHTS = b"fake cellpose weights for the integration test"


def _write_movie(path: Path) -> None:
    rng = np.random.default_rng(3)
    data = np.full((6, 2, 48, 52), 80, dtype=np.float32)
    yy, xx = np.indices((48, 52))
    for t in range(6):
        cell = (yy - 24) ** 2 + (xx - 18) ** 2 < 8**2
        data[t, 0][cell] += 500
        spot = np.exp(-((yy - 24) ** 2 + (xx - 18) ** 2) / 4.0)
        data[t, 1] += 300 * spot
        data[t] += rng.normal(0, 3, data[t].shape)
    tifffile.imwrite(
        path,
        np.clip(data, 0, 65535).astype(np.uint16),
        ome=True,
        photometric="minisblack",
        metadata={"axes": "TCYX", "PhysicalSizeX": 0.7, "PhysicalSizeY": 0.7},
    )


def _write_config(path: Path, output: Path) -> Path:
    path.write_text(
        f"""
input:
  axes: TCYX
  pixel_size_um: 0.8
channels:
  cell: 0
  organelle: 1
preprocess:
  background:
    method: global_median
segmentation:
  backend: cellpose
  cellpose:
    model: cpsam_v2
    auto_download: false
organelle:
  mode: whole_cell
tracking:
  target:
    initial_point_xy: [18, 24]
output:
  directory: {output}
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def fake_cellpose(tmp_path, monkeypatch):
    package = tmp_path / "site"
    module = package / "cellpose"
    module.mkdir(parents=True)
    (module / "__init__.py").write_text("__version__ = '0.0-test'\n", encoding="utf-8")
    (module / "models.py").write_text(
        "import numpy as np\n"
        "class CellposeModel:\n"
        "    seen = []\n"
        "    def __init__(self, gpu=False, pretrained_model=None):\n"
        "        CellposeModel.seen.append(pretrained_model)\n"
        "        self.pretrained_model = pretrained_model\n"
        "    def eval(self, frames, **kwargs):\n"
        "        masks = []\n"
        "        for frame in frames:\n"
        "            mask = np.zeros(frame.shape, dtype=np.uint32)\n"
        "            mask[16:32, 10:26] = 1\n"
        "            masks.append(mask)\n"
        "        return masks\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(package))
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path / "models"))
    models = tmp_path / "models"
    models.mkdir()
    weights = models / "cpsam_v2"
    weights.write_bytes(WEIGHTS)
    yield weights
    for name in [key for key in sys.modules if key == "cellpose" or key.startswith("cellpose.")]:
        sys.modules.pop(name, None)


def test_pipeline_passes_resolved_weights_and_records_provenance(tmp_path, fake_cellpose):
    movie = tmp_path / "movie.ome.tif"
    output = tmp_path / "results"
    _write_movie(movie)
    config = _write_config(tmp_path / "config.yaml", output)

    run_pipeline(movie, config)

    provenance = json.loads((output / "provenance.json").read_text(encoding="utf-8"))
    model = provenance["segmentation"]["model"]
    assert provenance["segmentation"]["backend"] == "cellpose"
    assert model["path"] == str(fake_cellpose)
    assert model["sha256"] == hashlib.sha256(WEIGHTS).hexdigest()
    assert model["downloaded_this_run"] is False
    assert model["family"] == "cpsam"
    assert model["backbone"] == "SAM ViT-L"

    import cellpose.models as fake

    # The engine hands Cellpose an absolute local path, so Cellpose's own loader
    # can never silently substitute a different model.
    assert fake.CellposeModel.seen == [str(fake_cellpose)]
    assert (output / "measurements.csv").is_file()


def test_pipeline_override_selects_other_model(tmp_path, fake_cellpose):
    movie = tmp_path / "movie.ome.tif"
    output = tmp_path / "results"
    _write_movie(movie)
    config = _write_config(tmp_path / "config.yaml", output)
    extra = fake_cellpose.parent / "cpsam"
    extra.write_bytes(WEIGHTS)

    run_pipeline(
        movie,
        config,
        overrides={"segmentation": {"cellpose": {"model": "cpsam"}}},
    )

    provenance = json.loads((output / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["segmentation"]["model"]["name"] == "cpsam"
    assert provenance["segmentation"]["model"]["path"] == str(extra)


def test_pipeline_fails_loudly_when_weights_missing(tmp_path, fake_cellpose):
    movie = tmp_path / "movie.ome.tif"
    output = tmp_path / "results"
    _write_movie(movie)
    config = _write_config(tmp_path / "config.yaml", output)
    fake_cellpose.unlink()

    with pytest.raises(ModelNotFoundError) as caught:
        run_pipeline(movie, config)
    assert "not cached" in str(caught.value)
    assert not output.exists()
