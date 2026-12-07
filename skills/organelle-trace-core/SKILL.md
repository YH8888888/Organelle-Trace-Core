---
name: organelle-trace-core
description: Quantify organelle fluorescence over time in a single tracked cell from a 2D+time TIFF or OME-TIFF movie. Use when a task involves per-cell fluorescence time series, background or photobleaching correction, delta F/F0, QC flags for microscopy movies, Cellpose / threshold / ilastik / imported-mask cell segmentation, or a Fiji-style rolling-ball background subtraction. Also use when someone asks whether a particular cell in a movie got brighter or dimmer, or needs reproducible measurements.csv, cell masks, or an auditable run of a TIFF.
license: BSD-3-Clause
---

# Organelle Trace Core

One movie in, one auditable results folder out.

The pipeline deliberately separates two images:

- the image used to **find cell masks** (`segmentation_view`), and
- the calibrated grayscale image used to **measure intensity** (`measurement`).

Never measure fluorescence from the coloured overlay: the overlay is for humans only, and source TIFF pixels are never overwritten.

## Scope

**Works:** 2D + time, one tracked cell quantified per run (or every track when you select none). TIFF/OME-TIFF, a directory of static TIFF frames, Cellpose weights pinned by SHA-256.

**Does not:** 3D organelle networks, tracking individual organelles, inferring missing acquisition settings. If those are required, say so instead of improvising.

## Check the environment first

```bash
python -m organelle_trace.cli models list     # package importable + which weights are cached
```

or, without arguments:

```bash
python scripts/check_ready.py                 # JSON: python, dependencies, cached models
```

`python -m organelle_trace.cli` and the `organelle-trace` entry point are equivalent; prefer the module form when the console script may not be on `PATH`.

Cellpose is an optional extra (`pip install -e ".[cellpose]"`). `models list` failing with an import error means the core is usable but `segmentation.backend: cellpose` is not.

## Workflow

### 1. Inspect before configuring anything

```bash
organelle-trace inspect MOVIE.tif --config analysis.yaml
```

Prints canonical shape, per-field metadata values with their source (`manual`, `ome`, `unknown`) and conflicts. Read `canonical_shape` (`[T, C, Z, Y, X]`) and `original_axes` from it; do not guess.

### 2. Decide `input.axes` and `channels` — this is the most common failure

| File | `input.axes` |
|---|---|
| One 2D plane | `YX` |
| Single-channel time series | `TYX` |
| One RGB / channel-last image | `YXC` |
| Multi-channel time series | `TCYX` |

`channels.cell` is what segmentation looks at; `channels.organelle` is what gets measured. They are independent — with a single-channel movie both are `0`.

If `original_axes` looks like `QYX` or a 3-D shape with a size-1 last axis, the writer was ambiguous: pass `YXC` for `508x508x1`, `TYX` for `12x508x508`.

### 3. Write a minimal config

```yaml
input:
  axes: TCYX
  pixel_size_um: 0.5
  time_interval_s: 20.0

channels:
  cell: 0
  organelle: 1

preprocess:
  background:
    method: rolling_ball   # gaussian | global_median | none
    radius_px: 50

segmentation:
  backend: cellpose        # threshold | cellpose | imported | ilastik
  cellpose:
    model: cpsam_v2
    gpu: true

tracking:
  backend: iou
  target:
    initial_point_xy: [36, 48]   # [x, y] — x first

organelle:
  mode: threshold          # whole_cell | threshold | spots

normalization:
  baseline_frames: [0, 1, 2, 3, 4]

output:
  directory: results
```

Every key, default, and constraint is in `references/config-reference.md`.

### 4. Validate before spending compute

```bash
organelle-trace validate-config analysis.yaml
```

This is cheap and catches unknown backends, bad colors, missing imported-mask paths. Do not skip it before a Cellpose run.

### 5. Run

```bash
organelle-trace run MOVIE.tif --config analysis.yaml
```

Useful flags: `--output DIR`, `--cellpose-model cpdino|cpsam_v2|cpsam|cpdino-vitb`, `--model-dir DIR`, `--no-model-download`.

First Cellpose run downloads ~1.2 GB of weights into `~/.cellpose/models`. If that looks like a hang, it is a download: check `models list`, and pass `--no-model-download` to fail fast instead.

### 6. Read the results

Start with `report.html`, then `measurements.csv`. The full file map and the meaning of every column are in `references/outputs.md`.

```bash
python scripts/summarize_outputs.py results/    # compact JSON: cells, QC pass rate, trend
```

## Choosing which cell to quantify

Three ways, in priority order:

1. `tracking.target.cell_number` — the number drawn on the overlay and listed in `cells.csv`. **Preferred when cells are crowded or touching**, because it cannot land on the wrong cell.
2. `tracking.target.initial_point_xy: [x, y]` — click a point inside the cell in frame 0.
3. `tracking.target.initial_label` — the frame-0 segmentation label id.

If none is set and the movie has more than one track, the run fails on purpose and lists the available cell numbers. That failure is a prompt to choose, not a bug.

## Interpreting the output

- `delta_f_over_f0` is `null` unless `normalization.baseline_frames` is set; it is `null` with flag `baseline_near_zero` when F0 ≈ 0.
- `background_corrected_sum` is the usual "how much signal in this cell" column; `raw_sum` keeps the un-subtracted value for auditing.
- `qc_pass` is `false` whenever any `qc_flags` is present. Flags are retained, never silently dropped. Common flags: `touches_edge`, `low_signal_to_background`, `saturated`, `cell_area_jump`, `track_gap`, `metadata_conflict`.
- `signal_to_background` is `raw_mean / local_background_raw`; values near 1 mean the cell is not distinguishable from its surroundings.

## Defaults worth keeping

| Setting | Default | Change it when |
|---|---|---|
| `preprocess.background.method` | `rolling_ball` | uniform illumination → `global_median`; smooth gradient → `gaussian` |
| `background.radius_px` | `50` | radius should exceed the largest foreground structure you must keep |
| `segmentation.backend` | `threshold` | dim or irregular cells → `cellpose`; masks already exist → `imported` |
| `organelle.mode` | `whole_cell` | puncta/aggregates → `threshold`; diffraction-limited dots → `spots` |
| `tracking.max_displacement_px` | `30` | fast cells → increase; identity swaps → decrease |

## Do not trust a plausible overlay

Before reporting biology: open `overlay_frame0.png` and `cell_labels.ome.tif`, confirm the mask covers the cell rather than a neighbour, and confirm QC flags are understood. A visually plausible overlay is not validation.

## Package map

- `references/config-reference.md` — every config key with type, default, and constraints
- `references/outputs.md` — every output file and measurement column
- `references/troubleshooting.md` — symptom → cause → fix, including the axes/channel traps
- `scripts/check_ready.py` — environment and model-cache readiness as JSON
- `scripts/summarize_outputs.py` — compact JSON summary of a results folder
