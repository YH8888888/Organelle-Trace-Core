from __future__ import annotations

import html
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np


def _svg_trace(rows: list[dict[str, Any]]) -> str:
    values = [row.get("delta_f_over_f0") for row in rows]
    label = "delta F/F0"
    if not any(value is not None and np.isfinite(float(value)) for value in values):
        values = [row.get("bleach_corrected") for row in rows]
        label = "background/bleach-corrected fluorescence"
    points = [
        (float(row["time"]), float(value))
        for row, value in zip(rows, values)
        if value is not None and np.isfinite(float(value))
    ]
    if len(points) < 2:
        return "<p>No finite time-series values were available for plotting.</p>"
    width, height, pad = 760, 260, 42
    xs = np.asarray([point[0] for point in points])
    ys = np.asarray([point[1] for point in points])
    xmin, xmax = float(xs.min()), float(xs.max())
    ymin, ymax = float(ys.min()), float(ys.max())
    if xmax == xmin:
        xmax = xmin + 1.0
    if ymax == ymin:
        ymax = ymin + 1.0
    xscaled = pad + (xs - xmin) / (xmax - xmin) * (width - 2 * pad)
    yscaled = height - pad - (ys - ymin) / (ymax - ymin) * (height - 2 * pad)
    polyline = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xscaled, yscaled))
    return f"""
    <p>{html.escape(label)}</p>
    <svg viewBox="0 0 {width} {height}" role="img" aria-label="Fluorescence time trace">
      <line x1="{pad}" y1="{height-pad}" x2="{width-pad}" y2="{height-pad}" class="axis"/>
      <line x1="{pad}" y1="{pad}" x2="{pad}" y2="{height-pad}" class="axis"/>
      <polyline points="{polyline}" class="trace"/>
      <text x="{pad}" y="{height-10}">{xmin:.3g}</text>
      <text x="{width-pad-30}" y="{height-10}">{xmax:.3g}</text>
      <text x="4" y="{pad}">{ymax:.3g}</text>
      <text x="4" y="{height-pad}">{ymin:.3g}</text>
    </svg>
    """


def write_report(
    path: str | Path,
    rows: list[dict[str, Any]],
    metadata: dict[str, Any],
    selected_track_id: int | None,
    overlay_preview: str | None = None,
    cells: list[dict[str, Any]] | None = None,
) -> None:
    flag_counts: Counter[str] = Counter()
    for row in rows:
        flag_counts.update(flag for flag in str(row.get("qc_flags") or "").split(";") if flag)
    passed = sum(bool(row.get("qc_pass")) for row in rows)
    conflicts = [
        key
        for key, field in metadata.get("fields", {}).items()
        if field.get("conflicts")
    ]
    unknown = [
        key
        for key, field in metadata.get("fields", {}).items()
        if field.get("source") == "unknown"
    ]
    flags_html = "".join(
        f"<tr><td>{html.escape(flag)}</td><td>{count}</td></tr>"
        for flag, count in sorted(flag_counts.items())
    ) or "<tr><td>None</td><td>0</td></tr>"
    conflict_text = ", ".join(conflicts) if conflicts else "None"
    unknown_text = ", ".join(unknown) if unknown else "None"
    selected_text = str(selected_track_id) if selected_track_id is not None else "all tracks"
    overlay_html = (
        f"""
  <h2>Image overlay</h2>
  <img class="overlay" src="{html.escape(overlay_preview)}" alt="Final-frame cell track and organelle overlay">
  <p class="note">Final frame with the complete trajectory history.</p>
  <p class="note">Default: only the tracked target cell is drawn (green outline,
  magenta fill, yellow number and centroid). The number is its stable track id
  on every frame. Set <code>output.cell_numbers.label_all: true</code> to number
  every cell when you still need to choose the target. The same drawing is
  <code>scripts/fiji_overlay.ijm</code>.</p>
  <p class="note">Open overlay.ome.tif in Fiji to inspect every frame.</p>
  <p class="note">The overlay base is background-corrected. Review
  background_model_frame0.ome.tif, background_corrected_frame0.ome.tif, and
  segmentation_input_frame0.ome.tif to audit the separation; source TIFF pixels
  are never overwritten.</p>
        """
        if overlay_preview
        else ""
    )
    cells_html = (
        "".join(
            "<tr><td>{cell_number}</td><td>{frames}</td><td>{first_frame}</td>"
            "<td>{last_frame}</td><td>{mean_area_px:.1f}</td>"
            "<td>{selected}</td></tr>".format(
                cell_number=int(cell["cell_number"]),
                frames=int(cell["frames"]),
                first_frame=int(cell["first_frame"]),
                last_frame=int(cell["last_frame"]),
                mean_area_px=float(cell["mean_area_px"]),
                selected=html.escape(str(cell["selected"])),
            )
            for cell in (cells or [])
        )
        or '<tr><td colspan="6">No cells were tracked.</td></tr>'
    )
    cells_section = f"""
  <h2>Cell numbers</h2>
  <p class="note">Each tracked cell keeps one number for the whole movie. The
  number is drawn on the overlay and matches the cell_number column in
  cells.csv and tracks.csv; set tracking.target.cell_number to quantify one of
  them.</p>
  <table><thead><tr><th>Cell number</th><th>Frames</th><th>First frame</th>
  <th>Last frame</th><th>Mean area (px^2)</th><th>Quantified</th></tr></thead>
  <tbody>{cells_html}</tbody></table>
  """
    document = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Organelle Trace report</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 920px; margin: 2rem auto; padding: 0 1rem; color: #18212b; }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit,minmax(160px,1fr)); gap: .8rem; }}
    .card {{ border: 1px solid #d8dee5; border-radius: 10px; padding: 1rem; background: #f8fafc; }}
    .value {{ font-size: 1.6rem; font-weight: 700; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border-bottom: 1px solid #d8dee5; padding: .5rem; text-align: left; }}
    svg {{ width: 100%; border: 1px solid #d8dee5; border-radius: 8px; background: white; }}
    .axis {{ stroke: #667; stroke-width: 1; }}
    .trace {{ fill: none; stroke: #2864dc; stroke-width: 2; }}
    .note {{ color: #59636e; }}
    .overlay {{ display: block; max-width: 100%; height: auto; image-rendering: auto; border: 1px solid #d8dee5; border-radius: 8px; }}
    .cyan {{ color: #008b9c; font-weight: 700; }}
    .yellow {{ color: #9a7b00; font-weight: 700; }}
    .magenta {{ color: #b00087; font-weight: 700; }}
    .white {{ background: #18212b; color: #ffffff; font-weight: 700; padding: 0 .3rem; border-radius: 3px; }}
  </style>
</head>
<body>
  <h1>Organelle Trace Core report</h1>
  <p class="note">QC flags are retained; no frames were silently deleted.</p>
  <div class="cards">
    <div class="card"><div class="value">{len(rows)}</div><div>Measured frames</div></div>
    <div class="card"><div class="value">{passed}</div><div>QC-pass frames</div></div>
    <div class="card"><div class="value">{html.escape(selected_text)}</div><div>Selection</div></div>
  </div>
  <h2>Time trace</h2>
  {_svg_trace(rows)}
  {overlay_html}
  {cells_section}
  <h2>QC flags</h2>
  <table><thead><tr><th>Flag</th><th>Frames</th></tr></thead><tbody>{flags_html}</tbody></table>
  <h2>Metadata audit</h2>
  <p>Fields with conflicting sources: {html.escape(conflict_text)}</p>
  <p>Fields not available: {html.escape(unknown_text)}</p>
  <p class="note">Use metadata.json and provenance.json for machine-readable details.</p>
</body>
</html>"""
    Path(path).write_text(document, encoding="utf-8")
