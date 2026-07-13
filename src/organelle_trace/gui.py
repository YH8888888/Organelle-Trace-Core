from __future__ import annotations

import binascii
import copy
import json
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

from .config import DEFAULT_CONFIG, load_config
from .io import read_tiff_input, resolve_tiff_sources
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


def build_analysis_config(values: dict[str, str]) -> dict[str, Any]:
    """Build a complete config from GUI strings; kept separate for testing."""

    config = copy.deepcopy(DEFAULT_CONFIG)
    axes = values["axes"].strip().upper()
    config["input"]["axes"] = None if axes in {"", "AUTO"} else axes
    config["input"]["pixel_size_um"] = _optional_float(values["pixel_size_um"])
    config["input"]["time_interval_s"] = _optional_float(values["time_interval_s"])
    config["channels"]["cell"] = int(values["cell_channel"])
    config["channels"]["organelle"] = int(values["organelle_channel"])
    config["segmentation"]["backend"] = values["segmentation_backend"]
    config["organelle"]["mode"] = values["organelle_mode"]
    background_method = values.get("background_method", "rolling_ball")
    config["preprocess"]["background"]["method"] = background_method
    radius = _optional_float(values.get("background_radius_px", "50"))
    if radius is not None:
        config["preprocess"]["background"]["radius_px"] = radius
    config["output"]["directory"] = values["output_directory"].strip() or "results"
    x = _optional_int(values.get("target_x", ""))
    y = _optional_int(values.get("target_y", ""))
    if (x is None) != (y is None):
        raise ValueError("Target X and Y must both be filled or both left blank")
    config["tracking"]["target"]["initial_point_xy"] = (
        [x, y] if x is not None and y is not None else None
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
        self.master.title("Organelle Trace")
        self.master.geometry("920x720")
        self.master.minsize(820, 620)
        self.image_paths: list[Path] = []
        self.grid(sticky="nsew")
        master.rowconfigure(0, weight=1)
        master.columnconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(9, weight=1)
        self.vars = self._variables()
        self._build()

    def _variables(self) -> dict[str, tk.StringVar]:
        return {
            "image": tk.StringVar(),
            "output_directory": tk.StringVar(value=str(Path.cwd() / "results")),
            "axes": tk.StringVar(value="Auto"),
            "pixel_size_um": tk.StringVar(),
            "time_interval_s": tk.StringVar(),
            "cell_channel": tk.StringVar(value="0"),
            "organelle_channel": tk.StringVar(value="0"),
            "segmentation_backend": tk.StringVar(value="threshold"),
            "organelle_mode": tk.StringVar(value="threshold"),
            "background_method": tk.StringVar(value="rolling_ball"),
            "background_radius_px": tk.StringVar(value="50"),
            "target_x": tk.StringVar(),
            "target_y": tk.StringVar(),
            "baseline_frames": tk.StringVar(value="0,1,2,3,4"),
            "imported_labels_path": tk.StringVar(),
            "imported_labels_axes": tk.StringVar(value="TYX"),
            "status": tk.StringVar(value="Choose a TIFF file to begin."),
        }

    def _build(self) -> None:
        title = ttk.Label(self, text="Organelle Trace", font=("Segoe UI", 18, "bold"))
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
        self._labeled_entry(settings, 2, "Frame interval (s)", "time_interval_s")
        self._labeled_entry(settings, 3, "Cell channel", "cell_channel")
        self._labeled_entry(settings, 4, "Organelle channel", "organelle_channel")
        self._labeled_entry(settings, 5, "Baseline frames", "baseline_frames")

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
        self._labeled_combo(
            analysis,
            4,
            "Background",
            "background_method",
            ["rolling_ball", "gaussian", "global_median", "none"],
        )
        self._labeled_entry(analysis, 5, "BG radius (px)", "background_radius_px")

        imported = ttk.Frame(self)
        imported.grid(row=6, column=0, columnspan=3, sticky="ew", pady=3)
        imported.columnconfigure(1, weight=1)
        ttk.Label(imported, text="Optional cell-mask TIFF").grid(row=0, column=0, sticky="w")
        ttk.Entry(imported, textvariable=self.vars["imported_labels_path"]).grid(
            row=0, column=1, sticky="ew", padx=6
        )
        ttk.Button(imported, text="Browse", command=self._choose_labels).grid(row=0, column=2)

        buttons = ttk.Frame(self)
        buttons.grid(row=7, column=0, columnspan=3, sticky="ew", pady=10)
        ttk.Button(buttons, text="Choose TIFF sequence", command=self._choose_sequence).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Inspect metadata", command=self._inspect).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Preview and select cell", command=self._preview).pack(side="left", padx=6)
        ttk.Button(buttons, text="Install Cellpose", command=self._install_cellpose).pack(side="left", padx=6)
        self.run_button = ttk.Button(buttons, text="Start analysis", command=self._run)
        self.run_button.pack(side="right")

        ttk.Label(self, textvariable=self.vars["status"]).grid(
            row=8, column=0, columnspan=3, sticky="w", pady=(0, 4)
        )
        self.log = ScrolledText(self, height=14, wrap="word", state="disabled")
        self.log.grid(row=9, column=0, columnspan=3, sticky="nsew")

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
    ) -> None:
        ttk.Label(parent, text=label).grid(row=0, column=column, sticky="w", padx=4)
        ttk.Combobox(
            parent, textvariable=self.vars[key], values=choices, state="readonly", width=15
        ).grid(row=1, column=column, sticky="ew", padx=4)

    def _choose_image(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose TIFF",
            filetypes=[("TIFF images", ("*.tif", "*.tiff")), ("All files", "*.*")],
        )
        if path:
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
        if self.image_paths:
            return self.image_paths[0] if len(self.image_paths) == 1 else list(self.image_paths)
        path = Path(self.vars["image"].get())
        if not path.exists():
            raise ValueError("Choose an existing TIFF file or TIFF sequence")
        return path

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
            image = read_tiff_input(self._input_source(), load_config(config_path))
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
            self.vars["status"].set(f"Selected target point: x={x}, y={y}")

        canvas.bind("<Button-1>", choose)

    def _run(self) -> None:
        try:
            _, config_path = self._prepared_config()
        except Exception as exc:
            messagebox.showerror("Invalid settings", str(exc))
            return
        image_path = self._input_source()
        output_path = self.vars["output_directory"].get()
        self.run_button.configure(state="disabled")
        self.vars["status"].set("Analysis is running...")
        self._write_log("Starting analysis...\n")

        def worker() -> None:
            try:
                output = run_pipeline(image_path, config_path, output_path)
                self.after(0, lambda: self._finished(output))
            except Exception as exc:
                self.after(0, lambda exc=exc: self._failed(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _finished(self, output: Path) -> None:
        self.run_button.configure(state="normal")
        self.vars["status"].set(f"Complete: {output}")
        self._write_log(
            f"Analysis complete.\nResults: {output}\n"
            "Open report.html for QC and the final-frame track overlay.\n"
            "Open overlay.ome.tif in Fiji to inspect all frames.\n"
        )
        messagebox.showinfo("Analysis complete", f"Results were written to:\n{output}")

    def _failed(self, exc: Exception) -> None:
        self.run_button.configure(state="normal")
        self.vars["status"].set("Analysis failed; no frames were silently discarded.")
        self._write_log(f"ERROR: {exc}\n")
        messagebox.showerror("Analysis failed", str(exc))

    def _install_cellpose(self) -> None:
        if not messagebox.askyesno(
            "Install Cellpose",
            "Cellpose and PyTorch are large downloads. Install them now?",
        ):
            return
        self.vars["status"].set("Installing Cellpose; this can take several minutes...")

        def worker() -> None:
            process = subprocess.run(
                [sys.executable, "-m", "pip", "install", "cellpose>=4.0"],
                capture_output=True,
                text=True,
                check=False,
            )
            message = process.stdout + "\n" + process.stderr
            self.after(0, lambda: self._write_log(message))
            if process.returncode == 0:
                self.after(0, lambda: self.vars["status"].set("Cellpose installed."))
                self.after(0, lambda: self.vars["segmentation_backend"].set("cellpose"))
            else:
                self.after(0, lambda: self.vars["status"].set("Cellpose installation failed."))

        threading.Thread(target=worker, daemon=True).start()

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
    OrganelleTraceApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
