"""Install the dinov3 package from a verified source zip.

cpdino does not need Meta's pretrained backbone files. Cellpose builds the
ViT with ``pretrained=False`` and then loads the encoder from the cpdino
checkpoint. ``https://dl.fbaipublicfiles.com/dinov3/...`` returns 403 without
a license, and saving that tiny XML body is what makes a "download" look
finished while the model cannot run. This installer never requests that URL.

The zip is accepted only when ``dinov3/hub/backbones.py`` matches the SHA-256
of the file in the GitHub main zip. A proxy that returns a different tree,
an HTML page, or a short stub is rejected.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .mirrors import dinov3_source_urls

# SHA-256 of dinov3/hub/backbones.py in facebookresearch/dinov3 main,
# fetched from codeload.github.com on 2026-12-08. ghfast.top served the
# same bytes. Update this when that file changes upstream.
BACKBONES_SHA256 = "6c9a18aca0b5fcb1fce439213a94a528e072376a6023718e03dbd9fcfaa10deb"
BACKBONES_SUFFIX = "dinov3/hub/backbones.py"
REQUIRED_SUFFIXES = (
    BACKBONES_SUFFIX,
    "dinov3/hub/utils.py",
    "dinov3/__init__.py",
)
MIN_ZIP_BYTES = 1_000_000
_VERSION_BUG = "if torch.__version__ >= (2, 1):"
_VERSION_FIX = (
    "if tuple(int(p) for p in torch.__version__.split('+')[0].split('.')[:2]) >= (2, 1):"
)


class Dinov3InstallError(RuntimeError):
    """The dinov3 package could not be installed from any source."""


def _log(message: str, log=None) -> None:
    if log is not None:
        log(message)
    else:
        print(message, file=sys.stderr)


def _download(url: str, timeout: float = 120.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "organelle-trace-core"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return response.read()


def _member(names: list[str], suffix: str) -> str | None:
    matches = [name for name in names if name.replace("\\", "/").endswith(suffix)]
    return matches[0] if len(matches) == 1 else (matches[0] if matches else None)


def verify_dinov3_zip(payload: bytes, expected_backbones_sha256: str | None = None) -> zipfile.ZipFile:
    """Raise ``Dinov3InstallError`` unless ``payload`` is the dinov3 source tree."""

    if len(payload) < MIN_ZIP_BYTES:
        raise Dinov3InstallError(
            f"Source archive is only {len(payload)} bytes, not the dinov3 tree."
        )
    if payload[:2] != b"PK":
        raise Dinov3InstallError("Source archive is not a zip file.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except zipfile.BadZipFile as exc:
        raise Dinov3InstallError(f"Source archive is not a valid zip: {exc}") from exc
    names = archive.namelist()
    missing = [suffix for suffix in REQUIRED_SUFFIXES if _member(names, suffix) is None]
    if missing:
        raise Dinov3InstallError(
            "Source archive has no dinov3 package (missing " + ", ".join(missing) + ")."
        )
    backbones_name = _member(names, BACKBONES_SUFFIX)
    digest = hashlib.sha256(archive.read(backbones_name)).hexdigest()
    expected = expected_backbones_sha256 or BACKBONES_SHA256
    if expected and expected != "PENDING" and digest != expected:
        raise Dinov3InstallError(
            "dinov3/hub/backbones.py SHA-256 does not match the GitHub file "
            f"(got {digest}, expected {expected}). Refusing this mirror."
        )
    return archive


def _patch_version_check(package_dir: Path) -> None:
    utils_path = package_dir / "hub" / "utils.py"
    if not utils_path.is_file():
        return
    text = utils_path.read_text(encoding="utf-8")
    if _VERSION_BUG in text:
        utils_path.write_text(text.replace(_VERSION_BUG, _VERSION_FIX, 1), encoding="utf-8")


def _copy_into_site_packages(package_dir: Path, python: str) -> None:
    completed = subprocess.run(
        [python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        raise Dinov3InstallError("Could not locate site-packages for that interpreter.")
    destination = Path(completed.stdout.strip().splitlines()[-1]) / "dinov3"
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(package_dir, destination)


def _verify_import(python: str) -> None:
    code = (
        "from dinov3.hub.backbones import dinov3_vitl16, dinov3_vitb16\n"
        "model = dinov3_vitl16(pretrained=False)\n"
        "assert model is not None\n"
    )
    completed = subprocess.run(
        [python, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise Dinov3InstallError(
            "dinov3 imported but could not build the ViT with pretrained=False. "
            "Meta's gated backbone weights were not downloaded; the cpdino "
            f"checkpoint supplies them.\n{detail}"
        )


def install_dinov3(python: str | None = None, log=None, force: bool = False) -> str:
    """Download, verify, and install dinov3. Returns the URL that was used."""

    python = python or sys.executable
    if not force:
        probe = subprocess.run(
            [python, "-c", "from dinov3.hub.backbones import dinov3_vitl16"],
            check=False,
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0:
            _log("dinov3 is already installed.", log)
            return "already-installed"

    errors: list[str] = []
    for url in dinov3_source_urls():
        _log(f"Trying dinov3 source {url}", log)
        try:
            payload = _download(url)
            archive = verify_dinov3_zip(payload)
        except (Dinov3InstallError, urllib.error.URLError, TimeoutError, OSError) as exc:
            errors.append(f"{url}: {exc}")
            _log(f"Rejected {url}: {exc}", log)
            continue
        with tempfile.TemporaryDirectory(prefix="dinov3-src-") as temporary:
            archive.extractall(temporary)
            backbones_name = _member(archive.namelist(), BACKBONES_SUFFIX)
            package_dir = Path(temporary) / Path(backbones_name).parent.parent
            _patch_version_check(package_dir)
            parent = package_dir.parent
            pip = subprocess.run(
                [
                    python,
                    "-m",
                    "pip",
                    "install",
                    "--no-deps",
                    "--disable-pip-version-check",
                    str(parent),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if pip.returncode != 0:
                _log("pip install --no-deps failed; copying the package.", log)
                try:
                    _copy_into_site_packages(package_dir, python)
                except Dinov3InstallError as exc:
                    errors.append(f"{url}: {exc}")
                    continue
        try:
            _verify_import(python)
        except Dinov3InstallError as exc:
            errors.append(f"{url}: {exc}")
            _log(str(exc), log)
            continue
        _log(f"Installed dinov3 from {url}", log)
        return url
    detail = "\n".join(errors) or "no source was configured"
    raise Dinov3InstallError(
        "Could not install dinov3 from any source.\n"
        + detail
        + "\nSet ORGANELLE_TRACE_DINOV3_URLS to a comma-separated list of zip URLs. "
        "Do not download the gated files on dl.fbaipublicfiles.com; use the cpdino checkpoint."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m organelle_trace.dinov3_setup",
        description=(
            "Download and install the dinov3 package used by CPDINO models. "
            "This does not download Meta's gated backbone weights."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reinstall even if dinov3 can already be imported",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        url = install_dinov3(force=args.force)
    except Dinov3InstallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"dinov3 source: {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
