# Outputs

Written into `output.directory` (or `--output DIR`). Nothing is written back to
the source images.

## Files

| File | What it is | Read it when |
|---|---|---|
| `report.html` | Human summary: QC counts, time trace, overlay, cell-number table | First look at a finished run |
| `measurements.csv` | One row per quantified frame, all fluorescence columns | The actual numbers |
| `qc.csv` | `track_id`, `frame`, `qc_pass`, `qc_flags`, conflicting metadata fields | Triaging a suspicious run |
| `cells.csv` | One row per tracked cell: number, frame span, mean area, selected flag | "Which cell did I measure?" |
| `cells_by_frame.csv` | One row per cell per frame: number, area in px and µm², centroid, whether it is the target, intensity when measured | A table of every cell, not only the target |
| `tracks.csv` | One row per tracked object per frame, including link IoU and displacement | Debugging identity swaps |
| `cell_labels.ome.tif` | `uint32` label image where the pixel value is the **cell number** | Checking masks in Fiji |
| `organelle_labels.ome.tif` | Organelle objects inside measured cells, numbered per frame | Checking what was measured |
| `overlay.ome.tif` | 8-bit RGB display movie: cyan selected boundary, magenta organelle region, yellow trajectory, white cell numbers | Watching the whole movie |
| `overlay_frame0.png` | First frame of the overlay | Fast visual check |
| `overlay_last_frame.png` | Last frame with full trajectory history; embedded in the report | The figure you usually want |
| `segmentation_input_frame0.ome.tif` | Exactly the image handed to the segmenter | "Did segmentation see the right thing?" |
| `background_model_frame0.ome.tif` | Estimated background | Auditing the background model |
| `background_corrected_frame0.ome.tif` | Background-subtracted measurement channel | Auditing subtraction |
| `metadata.json` | Every metadata field with value, unit, source, conflicts | Where a value came from |
| `provenance.json` | Software and package versions, input and config SHA-256, selected track, cell count, model file/checksum | Reproducing or citing a run |
| `preprocess.json` | Drift shifts per frame, background settings | Registration questions |
| `resolved_config.yaml` | The fully merged config actually used | The ground truth of "what settings ran" |
| `input_sequence.csv` | Frame → filename → SHA-256 map | Only for multi-file (static sequence) input |

## `cells_by_frame.csv` columns

| Column | Meaning |
|---|---|
| `cell_number` | Stable tracking id, the same number drawn on the overlay |
| `frame` | Frame index |
| `area_px` | Cell area in pixels |
| `area_um2` | `area_px * pixel_x * pixel_y`. Empty when neither a pixel size nor DPI was given |
| `centroid_x`, `centroid_y` | Centroid in pixels |
| `is_target` | `True` for the cell that `measurements.csv` quantifies |
| intensity columns | Filled for the quantified target; empty for the other cells |

`measurements.csv` is unchanged: it is still the quantified target only.

## `measurements.csv` columns

Identity and geometry:

| Column | Meaning |
|---|---|
| `track_id` | Stable cell number for the whole movie |
| `frame`, `label_id` | Frame index and the segmenter's own label in that frame |
| `centroid_y`, `centroid_x` | Centroid in pixels |
| `area_px` | Cell area in pixels |
| `time`, `time_unit` | From the frame times or `time_interval_s`; else frames |
| `cell_area_um2` | Only when both pixel sizes are known |

Linking diagnostics (from tracking): `link_iou`, `displacement_px`,
`area_change_fraction`, `gap_frames`.

Intensity, raw: `raw_sum`, `raw_mean`, `background_surface_mean`,
`local_background_raw`.

Intensity, background-corrected: `background_corrected_sum` (the usual
"total signal" column), `background_corrected_mean`, `_median`, `_p95`.

Organelle selection: `positive_area_px`, `positive_area_um2`,
`positive_fraction`, `positive_sum`, `positive_mean`,
`organelle_object_count`, `organelle_threshold`.

Quality: `signal_to_background` (= `raw_mean / local_background_raw`),
`saturation_fraction`, `focus_score`, `touches_edge`.

Normalization: `bleach_corrected`, `bleach_slope`, `baseline_value`,
`normalization_flags`, `delta_f_over_f0`, `robust_z`.

QC: `metadata_conflict_fields`, `qc_flags`, `qc_pass`.

## `cells.csv` columns

`cell_number`, `first_frame`, `last_frame`, `frames`, `area_px_sum`, `selected`,
`mean_area_px`.

`selected` is `yes` for the one cell that was quantified, `no` for every other
tracked cell. `cell_number` is the same number drawn on the overlay.

## Overlay legend

- cyan — boundary of the measured cell
- grey — boundary of the other tracked cells (helps identify numbers)
- magenta — organelle measurement region inside the measured cell
- yellow — centroid and trajectory history of the measured cell
- white — cell number (equals `track_id` / `cells.csv:cell_number`)

The overlay base is the background-corrected measurement channel. Intensity
values always come from the uncoloured planes, never from these pixels.

## Reading a run in three lines

1. `report.html` — does the trace match the biology?
2. `qc.csv` — which frames failed, and why?
3. `overlay_last_frame.png` — is the mask on the right cell?
