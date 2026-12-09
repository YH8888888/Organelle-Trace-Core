# Config reference

Every key the pipeline accepts, with its default and the validation that is
actually enforced by `organelle_trace.config`. Omitted keys fall back to these
defaults; unknown keys are carried through untouched but do nothing.

## `input`

| Key | Type | Default | Notes |
|---|---|---|---|
| `series` | int | `0` | TIFF series index for multi-series files |
| `axes` | string \| null | `null` | `YX`, `TYX`, `YXC`, `TCYX`, `TCZYX`, … `null` = use the file's axes |
| `pixel_size_um` | float \| null | `null` | > 0. Sets both axes unless overridden |
| `pixel_size_x_um` / `pixel_size_y_um` | float \| null | `null` | > 0. Override the per-axis size |
| `dpi` | float \| null | `null` | Alternative to µm/px: `µm/px = 25400 / DPI`. Ignored when any pixel-size field above is set; the log says which one won. With neither, `area_um2` stays empty |
| `time_interval_s` | float \| null | `null` | > 0. Frame spacing; without it time is in frames |
| `channel_names` | list \| null | `null` | Free-form labels for reporting |
| `exposure_ms` | float \| null | `null` | Recorded only; never used to rescale |
| `gain` | float \| null | `null` | Recorded only |
| `bioformats.enabled` | bool | `false` | Read metadata through Bio-Formats `showinf` |
| `bioformats.showinf_executable` | string | `showinf` | Path when it is not on `PATH` |

Missing pixel size or time interval is not an error: output stays in pixels or
frames and the field's `source` is recorded as `unknown`.

## `channels`

| Key | Type | Default |
|---|---|---|
| `cell` | int ≥ 0 | `0` |
| `organelle` | int ≥ 0 | `1` |

`cell` drives segmentation, `organelle` drives measurement. They may be equal.

## `preprocess`

| Key | Type | Default | Notes |
|---|---|---|---|
| `drift_correction.enabled` | bool | `false` | Phase-correlation registration before measurement |
| `drift_correction.max_shift_px` | float | `20` | Larger shifts are rejected rather than applied |
| `background.method` | enum | `rolling_ball` | `none`, `global_median`, `gaussian`, `rolling_ball` |
| `background.radius_px` | float | `50` | Required > 0 for `rolling_ball` |
| `background.sigma_px` | float | `60` | Used by `gaussian`. The GUI default is 60; a silent 25 under-segments some fields |
| `segmentation_use_background_corrected` | bool | `true` | Feed the corrected image to the segmenter |
| `segmentation_gaussian_sigma_px` | float | `1` | Denoising applied to the segmentation branch only |

The rolling-ball implementation follows Fiji's bright-object/background
separation using downsampled grayscale morphology. It never writes to the
source TIFF.

## `segmentation`

| Key | Type | Default |
|---|---|---|
| `backend` | enum | `threshold` — `threshold`, `cellpose`, `imported`, `ilastik` |
| `imported_labels_path` | path \| null | `null` (required when backend is `imported`) |
| `imported_labels_axes` | string \| null | `null` (required when the TIFF axes are ambiguous) |

### `segmentation.threshold`

| Key | Type | Default |
|---|---|---|
| `method` | enum | `otsu` — `otsu`, `percentile`, `absolute` |
| `value` | float \| null | `null` (required for `absolute`) |
| `percentile` | float | `90` |
| `min_object_size_px` | int | `50` |
| `fill_holes` | bool | `true` |
| `max_hole_size_px` | int \| null | `500` |

### `segmentation.cellpose`

| Key | Type | Default |
|---|---|---|
| `model` | string | `cpsam_v2` — catalog: `cpsam_v2`, `cpsam`, `cpdino`, `cpdino-vitb`, or a local `.pth` path |
| `model_directory` | path \| null | `null` = `~/.cellpose/models` |
| `auto_download` | bool | `true` |
| `expected_sha256` | hex \| null | `null` (pin to fail on a changed weight file) |
| `allow_unknown_model` | bool | `false` (accept an upstream name outside the catalog) |
| `gpu` | bool | `false` (MPS is selected automatically on Apple Silicon) |
| `batch_size` | int | `8` |
| `cellprob_threshold` | float | `0` |
| `flow_threshold` | float | `0.4` |

A model name outside the catalog raises at config validation instead of letting
Cellpose silently fall back to its own default.

### `segmentation.ilastik`

| Key | Type | Default |
|---|---|---|
| `probability_path` | path \| null | `null` (required) |
| `dataset` | string \| null | `null` (required only when the HDF5 has several datasets) |
| `axes` | string \| null | `null` (falls back to the dataset's `axistags`) |
| `foreground_channel` | int | `0` |
| `probability_threshold` | float | `0.5` |
| `min_object_size_px` | int | `50` |

## `tracking`

| Key | Type | Default |
|---|---|---|
| `backend` | enum | `iou` — `iou`, `imported` |
| `min_iou` | float | `0.05` |
| `max_displacement_px` | float | `30` |
| `max_area_change_fraction` | float | `1.0` |
| `max_gap_frames` | int | `0` |
| `imported_tracks_path` | path \| null | `null` (required when backend is `imported`) |

### `tracking.target`

| Key | Type | Default |
|---|---|---|
| `cell_number` | int ≥ 1 \| null | `null` — matches the numbers in `cells.csv` / the overlay |
| `initial_point_xy` | `[x, y]` \| null | `null` — **x first**, then y |
| `initial_label` | int \| null | `null` — frame-0 label id |

Precedence is `cell_number`, then `initial_label`, then `initial_point_xy`. With
none set, the run succeeds only when exactly one track exists.

## `organelle`

| Key | Type | Default |
|---|---|---|
| `mode` | enum | `whole_cell` — `whole_cell`, `threshold`, `spots` |

### `organelle.threshold`

| Key | Type | Default |
|---|---|---|
| `method` | enum | `otsu` |
| `value` | float \| null | `null` |
| `percentile` | float | `90` |
| `min_object_size_px` | int | `2` |

### `organelle.spots`

| Key | Type | Default |
|---|---|---|
| `sigma_px` | float | `1.5` (LoG scale, roughly the spot radius) |
| `threshold_sigma` | float | `3` (robust MAD-based threshold) |
| `min_distance_px` | int | `2` (minimum separation between accepted maxima) |

## `qc`

| Key | Type | Default | Flag raised |
|---|---|---|---|
| `saturation_fraction_warn` | float | `0.001` | `saturated` |
| `min_signal_to_background` | float | `1.2` | `low_signal_to_background` |
| `max_cell_area_change_fraction` | float | `0.4` | `cell_area_jump` |
| `min_focus_score` | float | `0` | `low_focus` |
| `edge_margin_px` | int | `1` | `touches_edge` |

QC only adds flags. It never deletes frames or rows.

## `normalization`

| Key | Type | Default |
|---|---|---|
| `bleach_correction` | enum | `none` — `none`, `exponential` |
| `bleach_reference` | string | `background_corrected_sum` |
| `baseline_frames` | list[int] \| null | `null` — without it `delta_f_over_f0` is `null` |
| `baseline_statistic` | enum | `median` — `median`, `mean` |

Exponential bleaching correction needs at least three usable points and a
negative slope; otherwise the row gets `bleach_fit_insufficient_points` or
`bleach_fit_nondecaying` and the uncorrected value is kept.

## `output`

| Key | Type | Default |
|---|---|---|
| `directory` | path | `results` |
| `cell_numbers.enabled` | bool | `true` |
| `cell_numbers.color` | `[R, G, B]` | `[255, 230, 0]` |
| `cell_numbers.scale` | int ≥ 1 \| null | `null` = auto (1–6 by image size) |
| `cell_numbers.label_all` | bool | `false` — number only the tracked target; `true` numbers every cell |
| `cell_numbers.show_all_cell_boundaries` | bool | `false` — same effect as `label_all` |

Each tracked cell is drawn with its stable track id as a number, on
`overlay.ome.tif` and both PNG previews. Disable it if the numbering would cover
the biology you need to look at.
