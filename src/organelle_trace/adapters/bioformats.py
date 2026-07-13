from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from ..exceptions import MetadataError


def extract_ome_xml(path: str | Path, executable: str = "showinf") -> str:
    """Return OME-XML emitted by the Bio-Formats ``showinf`` executable."""

    resolved = shutil.which(executable) if not Path(executable).exists() else executable
    if not resolved:
        raise MetadataError(
            f"Bio-Formats was requested but {executable!r} was not found. "
            "Install Bio-Formats command-line tools or disable input.bioformats.enabled."
        )
    command = [
        str(resolved),
        "-nopix",
        "-no-upgrade",
        "-novalid",
        "-omexml-only",
        str(Path(path).resolve()),
    ]
    process = subprocess.run(command, capture_output=True, text=True, check=False)
    if process.returncode != 0:
        message = process.stderr.strip() or process.stdout.strip()
        raise MetadataError(f"Bio-Formats metadata extraction failed: {message}")
    output = process.stdout
    start = output.find("<?xml")
    if start < 0:
        start = output.find("<OME")
    if start < 0:
        raise MetadataError("Bio-Formats did not return recognizable OME-XML")
    return output[start:].strip()
