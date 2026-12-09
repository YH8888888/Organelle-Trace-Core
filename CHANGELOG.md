# Changelog

All notable changes to Organelle Trace Core are documented here.

## Unreleased

- GUI and config: gaussian background sigma defaults to 60 px (it was 25, which
  split the sample into 8 cells instead of 9). The sigma and rolling-ball
  radius fields enable only for the method that uses them. `input.dpi` is an
  alternative to µm/px (`25400 / DPI`); an explicit pixel size wins and the
  choice is printed. `cells_by_frame.csv` has one row per cell per frame
  (`cell_number`, `frame`, `area_px`, `area_um2`, centroids, `is_target`, and
  intensity when that cell was measured). The GUI reports the cell count.
  Baseline frames default to `0` and are clamped so they cannot cover every
  frame. `python -m organelle_trace.dinov3_setup --help` prints help instead
  of installing;
- overlay: the default follows one cell (green outline, magenta fill, stable
  yellow number and centroid on every frame). `output.cell_numbers.label_all`
  numbers every cell when you still need to choose the target. The base image
  uses ImageJ Enhance Contrast 0.35% and gamma 0.60, and the outline matches
  `scripts/fiji_overlay.ijm`. A large rolling-ball radius no longer paints
  concentric rings;
- a Cellpose weight far smaller than the published file is `incomplete`, not
  cached, so a stub left by a blocked download cannot make the next run look
  finished. Public downloads are checked against the published size and
  SHA-256. Set `ORGANELLE_TRACE_MODEL_URLS` to replace the default host list;
- fix: Cellpose downloads that never started. A blocked Hugging Face response
  (or an empty/HTML stub left behind) was treated as a finished cache, and the
  GUI **Re-download** button then returned that stub without contacting the
  network. Downloads now reject error pages, fall back from `huggingface.co` to
  `HF_ENDPOINT` and `hf-mirror.com`, and the button actually starts a transfer.
  **Install Cellpose** reports a failure to launch pip (Windows `pythonw`, or a
  non-UTF-8 console) instead of spinning forever and never fetching weights;
- `scripts/install_dinov3.ps1`: one-command installer for the `cpdino`
  backbone dependency; picks the repository interpreter, redirects pip's temp
  and cache into a writable directory, falls back to copying the pure-Python
  package into `site-packages` when pip cannot build, and verifies the import
  before reporting success;
- `organelle-trace models list` marks a cached weight file as `unusable` and
  prints the missing backbone dependency, because `cpdino`/`cpdino-vitb` can be
  cached yet fail later with Cellpose's bare `NameError: name 'dinov3_vitl16'`;
- the GUI **Download model** button checks the backbone package before starting a
  1.2 GB transfer instead of failing afterwards;
- troubleshooting gains a firewall-proof DINOv3 install recipe (`git clone` +
  `pip install --no-deps`) and the "cached but unusable" distinction;
- `skills/organelle-trace-core/`: a self-contained agent skill (`SKILL.md`,
  config/output/troubleshooting references, and readiness plus
  results-summary scripts) so an AI agent can run and interpret the pipeline
  without reading the source; covered by `tests/test_skill_package.py`;
- fix: `organelle_trace.__version__` reported `0.1.0` while the distribution was
  `0.2.0`, so `provenance.json` recorded the wrong software version;
- cell numbering: every tracked cell is labelled with its stable track id on the
  overlay movie and previews, using a built-in 5x7 bitmap font (no new
  dependencies);
- new `cells.csv` inventory (number, frames, first/last frame, mean area,
  selected flag) and a "Cell numbers" table in `report.html`;
- `tracking.target.cell_number` and a GUI **Target cell #** field select the cell
  to quantify by number instead of by click;
- `output.cell_numbers` config block to toggle numbering, set the colour and
  scale, and outline the non-selected cells.

## 0.2.0 - 2026-12-07

- independent `model_manager` module for Cellpose weights: catalog, cache lookup,
  resumable streaming download, optional SHA-256 pinning, and progress callbacks;
- selectable Cellpose model (`cpdino`, `cpdino-vitb`, `cpsam_v2`, `cpsam`) in the
  GUI dropdown, YAML config, and `--cellpose-model` CLI flag;
- determinate download progress bar in the GUI and a single-line CLI reporter;
- model name/checksum validation instead of Cellpose's silent fallback;
- `provenance.json` now records the exact weight file, size, and SHA-256;
- macOS/Linux bash launchers (`start_organelle_trace.sh`,
  `START_ORGANELLE_TRACE.command`) with the same first-run setup flow as the
  Windows `.bat`, plus `--setup-only`, `--python`, and `--reset` options.

## 0.1.0 - 2026-07-13

First usable public alpha release.

- TIFF/OME-TIFF and naturally sorted static-TIFF sequence input;
- automatic axes and RGB signal-channel suggestions;
- threshold, imported-mask, ilastik, and optional Cellpose segmentation;
- selected-cell tracking, fluorescence quantification, QC, and normalization;
- Fiji-style rolling-ball background separation and preprocessing diagnostics;
- CSV, OME-TIFF label images, track/organelle overlays, and HTML reports;
- Windows graphical launcher and reproducible YAML/JSON provenance outputs.
