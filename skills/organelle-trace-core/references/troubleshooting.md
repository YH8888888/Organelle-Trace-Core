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

## Cellpose

| Symptom | Cause | Fix |
|---|---|---|
| `Cellpose backend requested; install organelle-trace-core[cellpose]` | Optional extra absent | `pip install -e ".[cellpose]"` |
| `Could not import CPDINO, run pip install git+…dinov3` | `cpdino` needs the DINOv3 backbone package | Install `dinov3`, or use `cpsam_v2` / `cpsam` |
| First run appears to hang | ~1.2 GB weight download | `organelle-trace models list` to see cache state; `models download NAME` to watch progress |
| `--no-model-download` fails immediately | Weight missing and downloads disabled | Download once, or point `--model-dir` at an existing cache |
| Model name rejected at validation | Not in the catalog (`cpsam_v2`, `cpsam`, `cpdino`, `cpdino-vitb`) | Use a catalog name, a local `.pth`, or set `allow_unknown_model: true` deliberately |
| GPU not used | `gpu: true` but no CUDA runtime | On Windows install a CUDA-enabled PyTorch; on Apple Silicon `gpu: true` selects MPS automatically |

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
