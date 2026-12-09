# Troubleshooting

Ordered by how often each one actually happens.

## Encoding and geometry

| Symptom | Cause | Fix |
|---|---|---|
| `preview_frame0.png` is blank or black | Axes or channel does not match the file | Set `input.axes` from the table in `SKILL.md`; check `channels.cell` |
| `The TIFF was interpreted as a 1 x N image` | A singleton dimension was read as a spatial axis | Use `YXC` for `H x W x 1`, `TYX` for `T x H x W` |
| `Segmentation shape (...) does not match image TYX` | Imported labels have a different T or Y/X than the movie | Re-export the mask with the same frames; set `imported_labels_axes` |
| `Imported labels must resolve to one channel and one Z plane` | The mask TIFF carries a colour or Z axis | Export a single-plane label image, or declare `imported_labels_axes` |
| `Imported labels must contain integer object IDs` | Mask was saved as float probabilities | Threshold it first; labels must be 0, 1, 2, … |

Cellpose input is the **segmentation branch**, not the raw file: background
correction and `segmentation_gaussian_sigma_px` are applied first. If masks look
worse than the raw image deserves, inspect `segmentation_input_frame0.ome.tif`
before blaming the model.

## Choosing the cell

| Symptom | Cause | Fix |
|---|---|---|
| `Multiple tracks were found…` | No target selected in a multi-cell movie | Set `tracking.target.cell_number` (preferred) or `initial_point_xy` |
| `tracking.target.cell_number N was not found` | Number does not exist, or tracking split the cell | Use a number from `cells.csv`; the error lists all available ones |
| `tracking target point is on background` | Clicked outside a cell, or the mask is offset | Move the point inside; check `cell_labels.ome.tif` |
| The wrong cell got quantified | Two cells overlap and the click landed in the neighbour | Switch to `cell_number` — it cannot land on the wrong cell |

Numbers in `cells.csv` are only as stable as the tracking. A track that breaks
mid-movie produces two numbers for one physical cell; that is reported, not
hidden. Tighten `max_displacement_px` / `min_iou`, or raise `max_gap_frames` if
cells blink out for a frame or two.

## Background and signal

| Symptom | Cause | Fix |
|---|---|---|
| Mask is smaller than the visible cell | Rolling-ball radius too small, so real signal was subtracted | Raise `background.radius_px` (start at 2–3× the cell radius) |
| Broad halo or ring dominates the mask | Radius too large, so the background model absorbed the cell | Lower the radius, or try `gaussian` |
| Everything flagged `low_signal_to_background` | Wrong `channels.organelle`, or background removed the signal | Verify the channel on `background_corrected_frame0.ome.tif` |
| `saturated` on many frames | Detector clipping, common with 8-bit exports | Nothing to fix retrospectively; note it and prefer raw 16-bit |
| `delta_f_over_f0` is empty | `normalization.baseline_frames` not set, or `baseline_near_zero` | Set baseline frames, or report `background_corrected_sum` instead |
| Baseline includes the after frame of a 2-frame stack | The old GUI default was `0,1,2,3,4` | Leave baseline as `0`. Frames that do not exist are dropped, and a baseline that covers every frame loses its last frame, with a log warning |
| `area_um2` is empty | No pixel size and no DPI | Set `input.pixel_size_um` or `input.dpi` (`µm/px = 25400 / DPI`). If both are set, the pixel size wins and the log says so |
| Gaussian finds too few cells | Sigma left at the old 25 px default | Use sigma 60 (`--background-sigma 60` or the GUI field). Radius applies only to rolling ball |

## Cellpose

| Symptom | Cause | Fix |
|---|---|---|
| `Cellpose backend requested; install organelle-trace-core[cellpose]` | Optional extra absent | `pip install -e ".[cellpose]"` |
| `Model 'cpdino' uses the DINOv3 ViT-L backbone, but the dinov3 package is not installed` | `cpdino` / `cpdino-vitb` need the separate DINOv3 package | Install it (below), or measure with `cpsam_v2` |
| `NameError: name 'dinov3_vitl16' is not defined` | Same missing package, but reported by Cellpose instead of Core: `cellpose/vit.py` swallows the import error | Same fix; prefer `organelle-trace models list`, which now marks such models `unusable` |
| `models list` says `cached` but the run fails | A weight file can be present while its backbone package is missing | Treat `cached, unusable` as not installed |
| GUI says `cached: 1.1 GB` for CPDINO | The weight file is present but `dinov3` is not installed | The status now says `dinov3 is missing`. Install with `python -m organelle_trace.dinov3_setup` (`--help` only prints help) |
| `start_organelle_trace.sh` exits before the window | This Python has no tkinter | Linux: `sudo apt install python3-tk`. Or `./start_organelle_trace.sh --python "$(uv python find 3.12)"` after `uv python install 3.12`. macOS: `brew install python-tk@3.12` |
| Chinese folder names are blank in the file dialog | Tk is using a Latin-only font | Install `fonts-noto-cjk` or `fonts-wqy-microhei` and start again. The GUI switches to that font when it is installed |
| First run appears to hang | ~1.2 GB weight download | `organelle-trace models list` to see cache state; `models download NAME` to watch progress |
| Download never starts, or a tiny file is "cached" | `huggingface.co` is blocked, or a previous attempt saved an error page | `export HF_ENDPOINT=https://hf-mirror.com` then `organelle-trace models download cpsam_v2 --force`. Delete an empty or HTML file in the cache if `models list` says `incomplete` |
| **Install Cellpose** spins and the weight download never follows | pip could not be started (Windows `pythonw`, or a console encoding error) and the error was discarded | Update to this version and click the button again; the dialog now shows the pip error. Or run `.venv\Scripts\python.exe -m pip install "cellpose>=4.0"` |
| `--no-model-download` fails immediately | Weight missing and downloads disabled | Download once, or point `--model-dir` at an existing cache |
| Model name rejected at validation | Not in the catalog (`cpsam_v2`, `cpsam`, `cpdino`, `cpdino-vitb`) | Use a catalog name, a local `.pth`, or set `allow_unknown_model: true` deliberately |
| Everything is slow, `torch.cuda.is_available()` is `False` | CPU-only PyTorch build | Expect minutes per frame; install a CUDA build of torch for GPU inference |
| GPU not used | `gpu: true` but no CUDA runtime | On Windows install a CUDA-enabled PyTorch; on Apple Silicon `gpu: true` selects MPS automatically |

### Installing the DINOv3 backbone behind a firewall

On Windows, run the repository's installer first — it picks the interpreter,
points pip's temp and cache at a writable directory, and falls back to copying
if pip cannot build:

```powershell
.\scripts\install_dinov3.ps1
```

The manual path is `pip install git+https://github.com/facebookresearch/dinov3`,
but it needs both PyPI and GitHub to be reachable, and pip has to write to a
temp directory it can actually use. When it fails, do it in two steps:

```bash
git clone --depth 1 https://github.com/facebookresearch/dinov3
pip install --no-deps ./dinov3        # --no-deps avoids re-resolving torch
```

`--no-deps` is the important part: dinov3's declared dependencies can drag in a
second PyTorch build. Dinov3 is pure Python, so it installs in seconds.

If even `pip install <local dir>` dies on a temp-directory permission error,
a working fallback is to copy the package into the environment and verify it:

```bash
cp -r dinov3 <venv>/Lib/site-packages/dinov3      # Windows
python -c "from dinov3.hub.backbones import dinov3_vitl16; print('ok')"
```

Then `organelle-trace models list` should stop printing `unusable` for `cpdino`.

On the reference 1760 x 1760 example, `cpsam_v2` and `cpdino` both found the same
9 cells, so switching model is a legitimate way to unblock yourself when the
backbone package cannot be installed.

## Presentation

| Symptom | Cause | Fix |
|---|---|---|
| Cell numbers cover the cell | Numbers placed above the bounding box, but the cell fills the frame | Lower `output.cell_numbers.scale`, change `color`, or set `enabled: false` |
| Too many numbers to read | Dense field | Use `show_all_cell_boundaries: false`, or quantify with a single target and rely on `cells.csv` |
| Overlay colours wash out the biology | Overlay is a display product | Use `background_corrected_frame0.ome.tif` for judgement; the overlay is not quantitative |

## Getting help from the run itself

`provenance.json` records the exact software versions, input and config hashes,
and (for Cellpose) the weight file and its SHA-256. When a result cannot be
reproduced later, that file is the first thing to compare — not the command line
you think you used.
