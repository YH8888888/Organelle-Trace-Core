from __future__ import annotations

import binascii
import copy
import json
import os
import queue
import struct
import subprocess
import sys
import threading
import zlib
from pathlib import Path
from typing import Any

import numpy as np
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
import tifffile
import yaml
from scipy import ndimage as ndi

from . import __version__
from .config import DEFAULT_CONFIG, load_config
from .io import read_tiff_input, resolve_tiff_sources
from .mirrors import index_host, pypi_indexes
from .model_manager import (
    DEFAULT_MODEL,
    DownloadProgress,
    backend_dependency_error,
    cache_is_usable,
    cached_model_path,
    display_choices,
    ensure_model,
    format_bytes,
    format_eta,
    model_directory,
    model_spec,
    name_for_display,
)
from .pipeline import run_pipeline
from .preprocess import preprocess


def _optional_float(value: str) -> float | None:
    value = value.strip()
    return None if not value else float(value)


def _optional_int(value: str) -> int | None:
    value = value.strip()
    return None if not value else int(value)


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", binascii.crc32(kind + payload) & 0xFFFFFFFF)
    )


def target_point_warning(frame: np.ndarray, x: int, y: int) -> str | None:
    """Warn when a click lands on a dim pixel that is unlikely to be a cell.

    The preview does not run Cellpose, so this is a brightness check on the
    frame the user is looking at. The pipeline still rejects a point that
    falls on background after segmentation.
    """

    if frame.ndim != 2:
        return None
    height, width = frame.shape
    if not (0 <= int(x) < width and 0 <= int(y) < height):
        return (
            f"Target point ({x}, {y}) is outside frame 0 "
            f"({width} x {height} pixels)."
        )
    value = float(frame[int(y), int(x)])
    finite = np.asarray(frame, dtype=float)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0 or not np.isfinite(value):
        return None
    cutoff = float(np.percentile(finite, 40))
    if value > cutoff:
        return None
    return (
        f"Target point ({x}, {y}) looks like background in frame 0 "
        f"(pixel {value:.4g}, below the 40th percentile {cutoff:.4g}). "
        "Click a brighter pixel inside a cell. "
        "A point that is still on background after segmentation is rejected "
        "before the rest of the analysis."
    )


def resolve_gui_input(image_text: str, image_paths: list[Path]) -> Path | list[Path]:
    """Return the TIFF the buttons should read, or raise before any output is written."""

    if image_paths:
        missing = [path for path in image_paths if not Path(path).is_file()]
        if missing:
            names = ", ".join(str(path) for path in missing)
            raise ValueError(f"Choose an existing TIFF file or TIFF sequence. Missing: {names}")
        return image_paths[0] if len(image_paths) == 1 else list(image_paths)
    text = image_text.strip()
    if not text:
        raise ValueError(
            "Choose a TIFF file before inspecting, previewing, or starting analysis."
        )
    path = Path(text)
    # Path("") is the current directory, which exists, so a blank box must not
    # be treated as an image. Only a real file is accepted.
    if not path.is_file():
        raise ValueError(f"Choose an existing TIFF file (not a folder): {path}")
    return path


def use_cjk_capable_font(root: tk.Misc) -> str | None:
    """Point Tk's default fonts at a CJK face when the system has one.

    The Tk file dialog on Linux draws with TkDefaultFont. A Latin-only font
    leaves Chinese folder names blank and untypeable. Returns the family used,
    or None when no CJK font is installed (see the troubleshooting note).
    """

    import tkinter.font as tkfont

    families = set(tkfont.families(root))
    preferred = (
        "Noto Sans CJK SC",
        "Noto Sans CJK JP",
        "Noto Sans SC",
        "Source Han Sans SC",
        "WenQuanYi Micro Hei",
        "WenQuanYi Zen Hei",
        "Droid Sans Fallback",
        "Arial Unicode MS",
    )
    family = next((name for name in preferred if name in families), None)
    if family is None:
        return None
    for font_name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(font_name).configure(family=family)
        except tk.TclError:
            continue
    root.option_add("*Font", (family, 10))
    return family


def grayscale_png(array: np.ndarray) -> bytes:
    """Encode a uint8 2D array as PNG without an extra imaging dependency."""

    pixels = np.ascontiguousarray(array, dtype=np.uint8)
    height, width = pixels.shape
    scanlines = b"".join(b"\x00" + pixels[row].tobytes() for row in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(scanlines, level=6))
        + _png_chunk(b"IEND", b"")
    )


def build_analysis_config(values: dict[str, Any]) -> dict[str, Any]:
    """Build a complete config from GUI strings; kept separate for testing."""

    config = copy.deepcopy(DEFAULT_CONFIG)
    axes = values["axes"].strip().upper()
    config["input"]["axes"] = None if axes in {"", "AUTO"} else axes
    config["input"]["pixel_size_um"] = _optional_float(values["pixel_size_um"])
    config["input"]["dpi"] = _optional_float(values.get("dpi", ""))
    config["input"]["time_interval_s"] = _optional_float(values["time_interval_s"])
    config["channels"]["cell"] = int(values["cell_channel"])
    config["channels"]["organelle"] = int(values["organelle_channel"])
    config["segmentation"]["backend"] = values["segmentation_backend"]
    cellpose = config["segmentation"]["cellpose"]
    if values.get("cellpose_model"):
        cellpose["model"] = name_for_display(str(values["cellpose_model"]))
    directory = str(values.get("cellpose_model_directory", "") or "").strip()
    cellpose["model_directory"] = directory or None
    auto_download = values.get("auto_download_model", True)
    cellpose["auto_download"] = (
        auto_download if isinstance(auto_download, bool) else str(auto_download) == "1"
    )
    config["organelle"]["mode"] = values["organelle_mode"]
    background_method = values.get("background_method", "gaussian")
    config["preprocess"]["background"]["method"] = background_method
    radius = _optional_float(values.get("background_radius_px", "50"))
    if radius is not None:
        config["preprocess"]["background"]["radius_px"] = radius
    sigma = _optional_float(values.get("background_sigma_px", ""))
    if sigma is not None:
        config["preprocess"]["background"]["sigma_px"] = sigma
    config["output"]["directory"] = values["output_directory"].strip() or "results"
    x = _optional_int(values.get("target_x", ""))
    y = _optional_int(values.get("target_y", ""))
    if (x is None) != (y is None):
        raise ValueError("Target X and Y must both be filled or both left blank")
    config["tracking"]["target"]["initial_point_xy"] = (
        [x, y] if x is not None and y is not None else None
    )
    # A cell number from the overlay wins over a clicked point: it is explicit.
    config["tracking"]["target"]["cell_number"] = _optional_int(
        values.get("target_cell_number", "")
    )
    label_all = values.get("label_all_cells", False)
    config["output"]["cell_numbers"]["label_all"] = (
        label_all if isinstance(label_all, bool) else str(label_all) == "1"
    )
    baseline_text = values.get("baseline_frames", "").strip()
    config["normalization"]["baseline_frames"] = (
        [int(item.strip()) for item in baseline_text.split(",") if item.strip()]
        if baseline_text
        else None
    )
    imported = values.get("imported_labels_path", "").strip()
    if config["segmentation"]["backend"] == "imported":
        if not imported:
            raise ValueError("Choose an imported label TIFF")
        config["segmentation"]["imported_labels_path"] = imported
        config["segmentation"]["imported_labels_axes"] = values.get(
            "imported_labels_axes", "TYX"
        ).strip().upper()
    return config


def suggest_axes(shape: tuple[int, ...], detected_axes: str) -> str | None:
    """Return a practical 2D/time axes suggestion for a TIFF series."""

    detected = detected_axes.upper()
    if len(detected) == len(shape) and not (set(detected) & {"Q", "I"}):
        if "S" in detected and "C" not in detected:
            detected = detected.replace("S", "C")
        if set(detected) <= set("TCZYX"):
            return detected
    if len(shape) == 2:
        return "YX"
    if len(shape) == 3:
        # Ordinary TIFF writers sometimes preserve a singleton sample/channel
        # dimension, e.g. 508x508x1, but label the axes ambiguously as QYX.
        if shape[-1] <= 4 and shape[0] > 8 and shape[1] > 8:
            return "YXC"
        return "TYX"
    if len(shape) == 4:
        if shape[-1] <= 4 and shape[-2] > 8 and shape[-3] > 8:
            return "TYXC"
        return "TCYX"
    return None


def inspect_tiff_layout(path: str | Path) -> tuple[tuple[int, ...], str, str | None]:
    with tifffile.TiffFile(path) as tif:
        series = tif.series[0]
        shape = tuple(int(size) for size in series.shape)
        detected_axes = str(series.axes)
    return shape, detected_axes, suggest_axes(shape, detected_axes)


def console_python() -> str:
    """Interpreter that can run pip.

    The Windows launcher starts the GUI with ``pythonw.exe``, which has no
    console. ``pythonw -m pip`` then fails before pip starts (invalid standard
    handles, or a decode error on a Chinese locale) and the failure is invisible.
    Prefer the sibling ``python.exe`` when it exists.
    """

    executable = Path(sys.executable)
    if executable.name.lower() in {"pythonw.exe", "pythonw"}:
        sibling = executable.with_name("python.exe")
        if sibling.is_file():
            return str(sibling)
    return str(executable)


def cellpose_install_command(
    executable: str | None = None, index_url: str | None = None
) -> list[str]:
    command = [executable or console_python(), "-m", "pip", "install", "cellpose>=4.0"]
    if index_url:
        command.extend(["--index-url", index_url, "--trusted-host", index_host(index_url)])
    return command


def install_cellpose_blocking() -> tuple[bool, str]:
    """Install Cellpose. Returns ``(ok, message)`` and does not raise.

    Indexes are tried in order (``ORGANELLE_TRACE_PYPI_INDEXES``, or PyPI,
    Tsinghua TUNA, Aliyun, then USTC). The message names the index that worked.
    """

    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "check": False,
    }
    if os.name == "nt":
        # pythonw has no console; a child that inherits that console fails to start.
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    notes: list[str] = []
    for index_url in pypi_indexes():
        try:
            completed = subprocess.run(cellpose_install_command(index_url=index_url), **kwargs)
        except Exception as exc:
            notes.append(f"{index_url}: could not be started: {exc}")
            continue
        output = f"{completed.stdout or ''}\n{completed.stderr or ''}".strip()
        if completed.returncode == 0:
            body = output or "Cellpose is already installed."
            return True, f"Installed Cellpose using {index_url}\n{body}"
        notes.append(
            f"{index_url}: "
            + (output or f"pip exited with status {completed.returncode} and no output.")
        )
    return False, "Cellpose installation failed on every index.\n" + "\n".join(notes)


def suggest_signal_channel(path: str | Path, axes: str) -> int:
    """Suggest the signal-richest plane for a small channel-last RGB TIFF."""

    axes = axes.upper()
    if not axes.endswith("C"):
        return 0
    with tifffile.TiffFile(path) as tif:
        array = np.asarray(tif.series[0].asarray())
    if array.ndim != len(axes) or array.shape[-1] not in {2, 3, 4}:
        return 0
    pixels = array.reshape(-1, array.shape[-1]).astype(float, copy=False)
    if pixels.shape[0] > 250_000:
        pixels = pixels[:: max(1, pixels.shape[0] // 250_000)]
    scores = []
    for index in range(pixels.shape[1]):
        finite = pixels[:, index][np.isfinite(pixels[:, index])]
        if finite.size:
            low, high = np.percentile(finite, [0.1, 99.9])
            scores.append(float(high - low))
        else:
            scores.append(float("-inf"))
    return int(np.argmax(scores))


class OrganelleTraceApp(ttk.Frame):
    def __init__(self, master: tk.Tk) -> None:
        super().__init__(master, padding=14)
        self.master = master
        self.master.title(f"Organelle Trace {__version__}")
        self.master.geometry("980x920")
        self.master.minsize(860, 700)
        self._preview_frame: np.ndarray | None = None
        self.image_paths: list[Path] = []
        self.grid(sticky="nsew")
        master.rowconfigure(0, weight=1)
        master.columnconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(10, weight=1)
        self.vars = self._variables()
        self._build()

    def _variables(self) -> dict[str, tk.Variable]:
        return {
            "image": tk.StringVar(),
            "output_directory": tk.StringVar(value=str(Path.cwd() / "results")),
            "axes": tk.StringVar(value="Auto"),
            "pixel_size_um": tk.StringVar(),
            "dpi": tk.StringVar(),
            "time_interval_s": tk.StringVar(),
            "cell_channel": tk.StringVar(value="0"),
            "organelle_channel": tk.StringVar(value="0"),
            "segmentation_backend": tk.StringVar(value="threshold"),
            "organelle_mode": tk.StringVar(value="threshold"),
            "background_method": tk.StringVar(value="gaussian"),
            "background_radius_px": tk.StringVar(value="50"),
            "background_sigma_px": tk.StringVar(value="60"),
            "target_x": tk.StringVar(),
            "target_y": tk.StringVar(),
            "target_cell_number": tk.StringVar(),
            "label_all_cells": tk.BooleanVar(value=False),
            "baseline_frames": tk.StringVar(value="0"),
            "imported_labels_path": tk.StringVar(),
            "imported_labels_axes": tk.StringVar(value="TYX"),
            "cellpose_model": tk.StringVar(
                value=next(
                    label
                    for label in display_choices()
                    if label.startswith(f"{DEFAULT_MODEL} —")
                )
            ),
            "cellpose_model_directory": tk.StringVar(),
            "auto_download_model": tk.BooleanVar(value=True),
            "status": tk.StringVar(value="Choose a TIFF file to begin."),
        }

    def _build(self) -> None:
        title = ttk.Label(
            self, text=f"Organelle Trace {__version__}", font=("Segoe UI", 18, "bold")
        )
        title.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(
            self,
            text="Select a TIFF, fill only known metadata, click the target cell, then run.",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 12))

        self._file_row(2, "TIFF file", "image", self._choose_image)
        self._file_row(3, "Results folder", "output_directory", self._choose_output)

        settings = ttk.LabelFrame(self, text="Image settings", padding=10)
        settings.grid(row=4, column=0, columnspan=3, sticky="ew", pady=6)
        for column in range(6):
            settings.columnconfigure(column, weight=1)
        self._labeled_combo(
            settings,
            0,
            "Axes",
            "axes",
            ["Auto", "YX", "CYX", "TYX", "TCYX", "YXC", "TYXC", "TZYX", "TCZYX"],
        )
        self._labeled_entry(settings, 1, "Pixel size (µm)", "pixel_size_um")
        self._labeled_entry(settings, 2, "DPI (if no µm)", "dpi")
        self._labeled_entry(settings, 3, "Frame interval (s)", "time_interval_s")
        self._labeled_entry(settings, 4, "Cell channel", "cell_channel")
        self._labeled_entry(settings, 5, "Organelle channel", "organelle_channel")
        self._labeled_entry(settings, 6, "Baseline frames", "baseline_frames")
        settings.columnconfigure(6, weight=1)

        analysis = ttk.LabelFrame(self, text="Analysis settings", padding=10)
        analysis.grid(row=5, column=0, columnspan=3, sticky="ew", pady=6)
        for column in range(6):
            analysis.columnconfigure(column, weight=1)
        self._labeled_combo(
            analysis, 0, "Cell segmentation", "segmentation_backend", ["threshold", "cellpose", "imported"]
        )
        self._labeled_combo(
            analysis, 1, "Organelle measurement", "organelle_mode", ["whole_cell", "threshold", "spots"]
        )
        self._labeled_entry(analysis, 2, "Target X", "target_x")
        self._labeled_entry(analysis, 3, "Target Y", "target_y")
        self.background_combo = self._labeled_combo(
            analysis,
            4,
            "Background",
            "background_method",
            ["gaussian", "rolling_ball", "global_median", "none"],
        )
        self.background_combo.bind(
            "<<ComboboxSelected>>", lambda _event: self._sync_background_fields()
        )
        ttk.Label(analysis, text="Target cell # (optional)").grid(
            row=2, column=0, sticky="w", padx=4, pady=(10, 0)
        )
        ttk.Entry(
            analysis, textvariable=self.vars["target_cell_number"], width=14
        ).grid(row=3, column=0, sticky="ew", padx=4)
        ttk.Checkbutton(
            analysis,
            text="Label every cell",
            variable=self.vars["label_all_cells"],
        ).grid(row=2, column=1, sticky="w", padx=4, pady=(10, 0))
        ttk.Label(
            analysis,
            text=(
                "Default overlay follows one cell: green outline, magenta fill, and "
                "its stable number on every frame. Turn on “Label every cell” to read "
                "a number, then put that number in Target cell # (it wins over X/Y)."
            ),
            wraplength=520,
            justify="left",
        ).grid(row=3, column=1, columnspan=5, sticky="w", padx=8)
        ttk.Label(analysis, text="Gaussian sigma (px)").grid(
            row=4, column=0, sticky="w", padx=4, pady=(10, 0)
        )
        self.sigma_entry = ttk.Entry(
            analysis, textvariable=self.vars["background_sigma_px"], width=14
        )
        self.sigma_entry.grid(row=5, column=0, sticky="ew", padx=4)
        ttk.Label(analysis, text="Rolling-ball radius (px)").grid(
            row=4, column=1, sticky="w", padx=4, pady=(10, 0)
        )
        self.radius_entry = ttk.Entry(
            analysis, textvariable=self.vars["background_radius_px"], width=14
        )
        self.radius_entry.grid(row=5, column=1, sticky="ew", padx=4)
        self.background_hint = ttk.Label(analysis, text="")
        self.background_hint.grid(row=5, column=2, columnspan=4, sticky="w", padx=8)
        self._sync_background_fields()

        model_frame = ttk.LabelFrame(self, text="Cellpose model", padding=10)
        model_frame.grid(row=6, column=0, columnspan=3, sticky="ew", pady=6)
        model_frame.columnconfigure(3, weight=1)
        ttk.Label(model_frame, text="Model").grid(row=0, column=0, sticky="w", padx=4)
        self.model_combo = ttk.Combobox(
            model_frame,
            textvariable=self.vars["cellpose_model"],
            values=display_choices(),
            state="readonly",
            width=26,
        )
        self.model_combo.grid(row=0, column=1, sticky="w", padx=4)
        self.model_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_model_status())
        self.download_button = ttk.Button(
            model_frame, text="Download model", command=self._download_selected_model
        )
        self.download_button.grid(row=0, column=2, padx=4)
        self.model_status = ttk.Label(model_frame, text="")
        self.model_status.grid(row=0, column=3, sticky="w", padx=8)
        ttk.Checkbutton(
            model_frame,
            text="Download automatically when missing",
            variable=self.vars["auto_download_model"],
        ).grid(row=1, column=0, columnspan=3, sticky="w", padx=4, pady=(8, 0))
        self.model_progress = ttk.Progressbar(
            model_frame, mode="determinate", maximum=100, length=280
        )
        self.model_progress.grid(row=1, column=3, sticky="ew", padx=8, pady=(8, 0))

        imported = ttk.Frame(self)
        imported.grid(row=7, column=0, columnspan=3, sticky="ew", pady=3)
        imported.columnconfigure(1, weight=1)
        ttk.Label(imported, text="Optional cell-mask TIFF").grid(row=0, column=0, sticky="w")
        ttk.Entry(imported, textvariable=self.vars["imported_labels_path"]).grid(
            row=0, column=1, sticky="ew", padx=6
        )
        ttk.Button(imported, text="Browse", command=self._choose_labels).grid(row=0, column=2)

        buttons = ttk.Frame(self)
        buttons.grid(row=8, column=0, columnspan=3, sticky="ew", pady=10)
        ttk.Button(buttons, text="Choose TIFF sequence", command=self._choose_sequence).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Inspect metadata", command=self._inspect).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Preview and select cell", command=self._preview).pack(side="left", padx=6)
        ttk.Button(buttons, text="Install Cellpose", command=self._install_cellpose).pack(side="left", padx=6)
        self.run_button = ttk.Button(buttons, text="Start analysis", command=self._run)
        self.run_button.pack(side="right")

        ttk.Label(self, textvariable=self.vars["status"]).grid(
            row=9, column=0, columnspan=3, sticky="w", pady=(0, 4)
        )
        self.log = ScrolledText(self, height=14, wrap="word", state="disabled")
        self.log.grid(row=10, column=0, columnspan=3, sticky="nsew")
        self._refresh_model_status()

    def _file_row(self, row: int, label: str, key: str, command: Any) -> None:
        ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", pady=3)
        ttk.Entry(self, textvariable=self.vars[key]).grid(
            row=row, column=1, sticky="ew", padx=6, pady=3
        )
        ttk.Button(self, text="Browse", command=command).grid(row=row, column=2, pady=3)

    def _labeled_entry(self, parent: ttk.Frame, column: int, label: str, key: str) -> None:
        ttk.Label(parent, text=label).grid(row=0, column=column, sticky="w", padx=4)
        ttk.Entry(parent, textvariable=self.vars[key], width=14).grid(
            row=1, column=column, sticky="ew", padx=4
        )

    def _labeled_combo(
        self, parent: ttk.Frame, column: int, label: str, key: str, choices: list[str]
    ) -> ttk.Combobox:
        ttk.Label(parent, text=label).grid(row=0, column=column, sticky="w", padx=4)
        combo = ttk.Combobox(
            parent, textvariable=self.vars[key], values=choices, state="readonly", width=15
        )
        combo.grid(row=1, column=column, sticky="ew", padx=4)
        return combo

    def _sync_background_fields(self) -> None:
        method = str(self.vars["background_method"].get())
        if method == "gaussian":
            self.sigma_entry.configure(state="normal")
            self.radius_entry.configure(state="disabled")
            self.background_hint.configure(
                text="Gaussian uses sigma (px). The rolling-ball radius is ignored."
            )
        elif method == "rolling_ball":
            self.sigma_entry.configure(state="disabled")
            self.radius_entry.configure(state="normal")
            self.background_hint.configure(
                text="Rolling ball uses radius (px). Gaussian sigma is ignored."
            )
        else:
            self.sigma_entry.configure(state="disabled")
            self.radius_entry.configure(state="disabled")
            self.background_hint.configure(
                text=f"{method} does not use sigma or radius."
            )

    def _clear_target(self) -> None:
        self.vars["target_x"].set("")
        self.vars["target_y"].set("")
        self.vars["target_cell_number"].set("")
        self._preview_frame = None

    def _choose_image(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose TIFF",
            filetypes=[("TIFF images", ("*.tif", "*.tiff")), ("All files", "*.*")],
        )
        if path:
            self._clear_target()
            self.image_paths = [Path(path)]
            self.vars["image"].set(path)
            self.vars["output_directory"].set(str(Path(path).with_name(Path(path).stem + "_results")))
            self._apply_image_layout(Path(path), sequence_count=1)

    def _choose_sequence(self) -> None:
        selected = filedialog.askopenfilenames(
            title="Choose static TIFF frames",
            filetypes=[("TIFF images", ("*.tif", "*.tiff")), ("All files", "*.*")],
        )
        if not selected:
            return
        try:
            paths = resolve_tiff_sources(list(selected))
            if len(paths) < 2:
                raise ValueError("Choose at least two TIFF files for a sequence")
            self._clear_target()
            self.image_paths = paths
            self.vars["image"].set(
                f"{len(paths)} TIFF frames: {paths[0].name} ... {paths[-1].name}"
            )
            self.vars["output_directory"].set(str(paths[0].parent / "sequence_results"))
            self._apply_image_layout(paths[0], sequence_count=len(paths))
            self._write_log(
                "Sequence order:\n" + "\n".join(
                    f"  {index}: {path.name}" for index, path in enumerate(paths)
                )
            )
        except Exception as exc:
            messagebox.showerror("TIFF sequence failed", str(exc))

    def _apply_image_layout(self, path: Path, sequence_count: int) -> None:
        try:
            shape, detected, suggested = inspect_tiff_layout(path)
            if suggested:
                self.vars["axes"].set(suggested)
            choice = suggested or "Auto"
            channel_note = ""
            if suggested == "YXC" and shape[-1] in {2, 3, 4}:
                channel = suggest_signal_channel(path, suggested)
                self.vars["cell_channel"].set(str(channel))
                self.vars["organelle_channel"].set(str(channel))
                channel_note = f", suggested signal channel={channel}"
            prefix = f"{sequence_count} frames; " if sequence_count > 1 else ""
            message = (
                f"{prefix}TIFF shape={shape}, reported axes={detected}, using axes={choice}"
                f"{channel_note}. Confirm channel numbers."
            )
            self.vars["status"].set(message)
            self._write_log(message)
        except Exception as exc:
            self.vars["axes"].set("Auto")
            self.vars["status"].set(f"TIFF selected; layout inspection failed: {exc}")

    def _choose_output(self) -> None:
        path = filedialog.askdirectory(title="Choose results folder")
        if path:
            self.vars["output_directory"].set(path)

    def _choose_labels(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose label TIFF", filetypes=[("TIFF labels", "*.tif *.tiff")]
        )
        if path:
            self.vars["imported_labels_path"].set(path)
            self.vars["segmentation_backend"].set("imported")

    def _values(self) -> dict[str, str]:
        return {key: variable.get() for key, variable in self.vars.items()}

    def _input_source(self) -> Path | list[Path]:
        return resolve_gui_input(str(self.vars["image"].get()), self.image_paths)

    def _prepared_config(self) -> tuple[dict[str, Any], Path]:
        self._input_source()
        config = build_analysis_config(self._values())
        output = Path(config["output"]["directory"])
        output.mkdir(parents=True, exist_ok=True)
        config_path = output / "analysis.generated.yaml"
        config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        # Run the same validation path as the CLI.
        load_config(config_path)
        return config, config_path

    def _inspect(self) -> None:
        try:
            _, config_path = self._prepared_config()
            config = load_config(config_path)
            image = read_tiff_input(self._input_source(), config)
            note = config.get("_calibration_note")
            if note:
                self._write_log(str(note))
            self._write_log(json.dumps(image.metadata_dict(), indent=2, ensure_ascii=False))
            self.vars["status"].set("Metadata inspection complete.")
        except Exception as exc:
            messagebox.showerror("Metadata inspection failed", str(exc))

    def _preview(self) -> None:
        try:
            _, config_path = self._prepared_config()
            config = load_config(config_path)
            image = read_tiff_input(self._input_source(), config)
            channel = int(config["channels"]["cell"])
            prepared = preprocess(image, config)
            frame = prepared.segmentation_view[0].astype(float)
            self._preview_frame = frame
            note = config.get("_calibration_note")
            if note:
                self._write_log(str(note))
            if min(frame.shape) <= 1:
                raise ValueError(
                    f"The TIFF was interpreted as a {frame.shape[1]} x {frame.shape[0]} image. "
                    "One spatial dimension is only 1 pixel, so Axes is incorrect. "
                    "Choose the TIFF again to auto-detect Axes; for a single 2D image use YX, "
                    "and for a height x width x 1 image use YXC."
                )
            finite = frame[np.isfinite(frame)]
            if not finite.size:
                raise ValueError("The first frame has no finite pixels")
            # Sparse fluorescence can occupy <0.5% of pixels, so retain a much
            # higher upper percentile than conventional microscopy display.
            low, high = np.percentile(finite, [0.1, 99.95])
            if not np.isfinite(high - low) or high <= low:
                low, high = float(np.min(finite)), float(np.max(finite))
            scaled = np.clip((frame - low) / max(high - low, 1e-9), 0, 1)
            # A mild gamma lift keeps uneven background visible while retaining
            # very bright puncta for target selection.
            source = np.uint8(np.power(scaled, 0.65) * 255)
            max_width, max_height = 760, 580
            ratio = min(max_width / source.shape[1], max_height / source.shape[0], 1.0)
            display = (
                ndi.zoom(source, zoom=ratio, order=1, prefilter=False)
                if ratio < 1.0
                else source
            )
            preview_path = Path(config["output"]["directory"]).resolve() / "preview_frame0.png"
            preview_path.write_bytes(grayscale_png(display))
            self._write_log(
                "Preview frame: "
                f"shape={frame.shape}, channel={channel}, "
                f"background={config['preprocess']['background']['method']}, "
                f"min={float(np.min(finite)):.4g}, "
                f"max={float(np.max(finite)):.4g}, display=[{low:.4g}, {high:.4g}]\n"
                f"Preview PNG: {preview_path}"
            )
            self._show_preview(
                preview_path,
                display.shape,
                (source.shape[1], source.shape[0]),
                ratio,
            )
        except Exception as exc:
            messagebox.showerror("Preview failed", str(exc))

    def _show_preview(
        self,
        preview_path: Path,
        display_shape: tuple[int, int],
        original_size: tuple[int, int],
        ratio: float,
    ) -> None:
        window = tk.Toplevel(self)
        window.title("Click inside the target cell in frame 0")
        photo = tk.PhotoImage(file=str(preview_path), format="png")
        canvas = tk.Canvas(
            window,
            width=display_shape[1],
            height=display_shape[0],
            cursor="crosshair",
            background="#202020",
        )
        canvas.pack()
        canvas.create_image(0, 0, image=photo, anchor="nw")
        canvas.image = photo
        window.preview_photo = photo
        ttk.Label(
            window,
            text=(
                "Click inside the cell used for tracking. "
                f"If the canvas is blank, open {preview_path.name} in the results folder."
            ),
        ).pack(pady=6)

        def choose(event: tk.Event) -> None:
            x = min(original_size[0] - 1, max(0, int(round(event.x / ratio))))
            y = min(original_size[1] - 1, max(0, int(round(event.y / ratio))))
            self.vars["target_x"].set(str(x))
            self.vars["target_y"].set(str(y))
            canvas.delete("target")
            canvas.create_line(event.x - 8, event.y, event.x + 8, event.y, fill="red", width=2, tags="target")
            canvas.create_line(event.x, event.y - 8, event.x, event.y + 8, fill="red", width=2, tags="target")
            warning = target_point_warning(self._preview_frame, x, y) if self._preview_frame is not None else None
            if warning:
                self._write_log(warning)
                self.vars["status"].set(warning)
                messagebox.showwarning("Target point looks like background", warning, parent=window)
            else:
                self.vars["status"].set(f"Selected target point: x={x}, y={y}")

        canvas.bind("<Button-1>", choose)

    def _reset_progress(self) -> None:
        self.model_progress.stop()
        self.model_progress.configure(mode="determinate", value=0)

    def _on_model_progress(self, sample: DownloadProgress) -> None:
        fraction = sample.fraction
        if fraction is None:
            if self.model_progress.cget("mode") != "indeterminate":
                self.model_progress.configure(mode="indeterminate")
                self.model_progress.start(15)
            self.vars["status"].set(
                f"Downloading {sample.model} weights: {format_bytes(sample.downloaded)}"
            )
            return
        if self.model_progress.cget("mode") != "determinate":
            self.model_progress.stop()
            self.model_progress.configure(mode="determinate")
        self.model_progress.configure(value=fraction * 100)
        total = f"/{format_bytes(sample.total)}" if sample.total else ""
        self.vars["status"].set(
            f"Downloading {sample.model} weights: "
            f"{fraction * 100:.1f}% ({format_bytes(sample.downloaded)}{total}, "
            f"{format_bytes(sample.rate_bytes_per_s)}/s, "
            f"ETA {format_eta(sample.eta_seconds)})"
        )

    def _pump(
        self,
        channel: "queue.Queue[tuple[str, object]]",
        on_done,
        on_error,
        interval: int = 100,
    ) -> None:
        """Drain a worker queue on the Tk thread; keeps the UI responsive."""

        def check() -> None:
            try:
                while True:
                    kind, payload = channel.get_nowait()
                    if kind == "progress":
                        self._on_model_progress(payload)  # type: ignore[arg-type]
                    elif kind == "done":
                        on_done(payload)
                        return
                    elif kind == "error":
                        on_error(payload)
                        return
            except queue.Empty:
                pass
            self.after(interval, check)

        self.after(interval, check)

    def _run(self) -> None:
        try:
            _, config_path = self._prepared_config()
        except Exception as exc:
            messagebox.showerror("Invalid settings", str(exc))
            return
        if not self._confirm_target_point():
            return
        image_path = self._input_source()
        output_path = self.vars["output_directory"].get()
        self.run_button.configure(state="disabled")
        self._reset_progress()
        self.vars["status"].set("Analysis is running...")
        self._write_log("Starting analysis...\n")
        channel: queue.Queue[tuple[str, object]] = queue.Queue()

        def worker() -> None:
            try:
                output = run_pipeline(
                    image_path,
                    config_path,
                    output_path,
                    progress=lambda sample: channel.put(("progress", sample)),
                )
                channel.put(("done", output))
            except Exception as exc:
                channel.put(("error", exc))

        self._pump(channel, self._finished, self._failed)
        threading.Thread(target=worker, daemon=True).start()

    def _cell_count(self, output: Path) -> int | None:
        provenance = Path(output) / "provenance.json"
        if not provenance.is_file():
            return None
        try:
            payload = json.loads(provenance.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        count = payload.get("cell_count")
        return int(count) if isinstance(count, int) else None

    def _confirm_target_point(self) -> bool:
        x = _optional_int(str(self.vars["target_x"].get()))
        y = _optional_int(str(self.vars["target_y"].get()))
        if x is None or y is None:
            return True
        frame = self._preview_frame
        if frame is None:
            try:
                config = build_analysis_config(self._values())
                image = read_tiff_input(self._input_source(), config)
                prepared = preprocess(image, config)
                frame = prepared.segmentation_view[0].astype(float)
                self._preview_frame = frame
            except Exception:
                return True
        warning = target_point_warning(frame, x, y)
        if warning is None:
            return True
        self._write_log(warning)
        return bool(
            messagebox.askyesno(
                "Target point looks like background",
                warning + "\n\nContinue anyway?",
            )
        )

    def _finished(self, output: Path) -> None:
        self.run_button.configure(state="normal")
        count = self._cell_count(Path(output))
        count_line = f"Cells found: {count}." if count is not None else "Analysis complete."
        self.vars["status"].set(f"{count_line} {output}")
        self._write_log(
            f"{count_line}\nResults: {output}\n"
            "Per-cell rows are in cells_by_frame.csv. "
            "measurements.csv is the quantified target.\n"
            "Open report.html for QC and the final-frame track overlay.\n"
            "Open overlay.ome.tif in Fiji to inspect all frames.\n"
        )
        messagebox.showinfo(
            "Analysis complete",
            f"{count_line}\n\nResults were written to:\n{output}",
        )

    def _failed(self, exc: Exception) -> None:
        self.run_button.configure(state="normal")
        self.vars["status"].set("Analysis failed; no frames were silently discarded.")
        self._write_log(f"ERROR: {exc}\n")
        messagebox.showerror("Analysis failed", str(exc))

    def _refresh_model_status(self) -> None:
        name = name_for_display(str(self.vars["cellpose_model"].get()))
        directory = str(self.vars["cellpose_model_directory"].get() or "").strip() or None
        path = cached_model_path(name, directory)
        if backend_dependency_error(model_spec(name)):
            self.model_status.configure(text="dinov3 is missing")
            self.download_button.configure(text="Download model")
            return
        if path is not None and cache_is_usable(path):
            try:
                size = path.stat().st_size
            except OSError:
                size = None
            self.model_status.configure(text=f"cached: {format_bytes(size)}")
            self.download_button.configure(text="Re-download")
        elif path is not None:
            self.model_status.configure(
                text="cached file is empty or not weights; download again"
            )
            self.download_button.configure(text="Download model")
        else:
            self.model_status.configure(
                text=f"not cached in {model_directory(directory)}"
            )
            self.download_button.configure(text="Download model")

    def _download_selected_model(self) -> None:
        name = name_for_display(str(self.vars["cellpose_model"].get()))
        directory = str(self.vars["cellpose_model_directory"].get() or "").strip() or None
        # Check the backbone package first: without this, CPDINO downloads 1.2 GB
        # and only fails later, inside Cellpose, with a bare NameError.
        blocker = backend_dependency_error(model_spec(name))
        if blocker is not None:
            self.vars["status"].set(f"{name} needs an extra package.")
            self._write_log(f"ERROR: {blocker}\n")
            messagebox.showerror("Missing dependency", blocker)
            return
        existing = cached_model_path(name, directory)
        # The button is an explicit request. A file that is already present used
        # to make this a no-op (including a stub left by a blocked download), so
        # "Re-download" never contacted the network.
        replace_existing = existing is not None and cache_is_usable(existing)
        self.download_button.configure(state="disabled")
        self._reset_progress()
        self.vars["status"].set(f"Contacting the model host for {name}...")
        channel: queue.Queue[tuple[str, object]] = queue.Queue()

        def worker() -> None:
            try:
                resolution = ensure_model(
                    name,
                    directory=directory,
                    auto_download=True,
                    progress=lambda sample: channel.put(("progress", sample)),
                    force_download=replace_existing,
                )
                channel.put(("done", resolution))
            except Exception as exc:
                channel.put(("error", exc))

        def done(resolution: Any) -> None:
            self.download_button.configure(state="normal")
            self.model_progress.configure(value=100)
            self.vars["status"].set(
                f"{resolution.name} is ready ({format_bytes(resolution.size_bytes)})."
            )
            self._write_log(
                f"Cellpose model ready: {resolution.path}\n"
                f"size={resolution.size_bytes} bytes\nsha256={resolution.sha256}\n"
                "Record sha256 in segmentation.cellpose.expected_sha256 to pin it.\n"
            )
            self._refresh_model_status()

        def failed(exc: Exception) -> None:
            self.download_button.configure(state="normal")
            self._reset_progress()
            self.vars["status"].set("Model download failed.")
            self._write_log(f"ERROR: {exc}\n")
            messagebox.showerror("Model download failed", str(exc))

        self._pump(channel, done, failed)
        threading.Thread(target=worker, daemon=True).start()

    def _install_cellpose(self) -> None:
        if not messagebox.askyesno(
            "Install Cellpose",
            "Cellpose and PyTorch are large downloads. Install them now?",
        ):
            return
        self.vars["status"].set("Installing Cellpose; this can take several minutes...")
        self._reset_progress()
        self.model_progress.configure(mode="indeterminate")
        self.model_progress.start(15)
        channel: queue.Queue[tuple[str, object]] = queue.Queue()

        def worker() -> None:
            # Never touch Tk from this thread. A failure to spawn pip used to die
            # here with no dialog, so the weight download was never started.
            channel.put(("done", install_cellpose_blocking()))

        def done(payload: object) -> None:
            ok, message = payload  # type: ignore[misc]
            self._after_pip(bool(ok), str(message))

        def failed(exc: Exception) -> None:
            self._reset_progress()
            self.vars["status"].set("Cellpose installation failed to start.")
            self._write_log(f"ERROR: {exc}\n")
            messagebox.showerror(
                "Cellpose installation failed",
                f"The installer could not be started:\n{exc}",
            )

        self._pump(channel, done, failed)
        threading.Thread(target=worker, daemon=True).start()

    def _after_pip(self, ok: bool, output: str = "") -> None:
        self._reset_progress()
        if output.strip():
            self._write_log(output)
        if not ok:
            self.vars["status"].set("Cellpose installation failed.")
            detail = output.strip() or "pip failed without any output."
            messagebox.showerror("Cellpose installation failed", detail[-4000:])
            return
        self.vars["segmentation_backend"].set("cellpose")
        self.vars["status"].set("Cellpose installed. Starting the model download...")
        self._write_log(
            "Cellpose installed. Downloading the selected model next; "
            "Cellpose itself would fetch it on first analysis with no progress bar.\n"
        )
        self._download_selected_model()

    def _write_log(self, message: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", message.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")


def main() -> None:
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    family = use_cjk_capable_font(root)
    if family is None:
        print(
            "No CJK-capable Tk font was found. Chinese folder names may be blank "
            "in the file dialog. Install fonts-noto-cjk or fonts-wqy-microhei.",
            file=sys.stderr,
        )
    OrganelleTraceApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
