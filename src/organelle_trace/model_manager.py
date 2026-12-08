"""Pretrained Cellpose weight catalog, cached lookup, and verified download.

The analysis engine never lets Cellpose resolve its own weights. Cellpose's
loader silently falls back to a different model when a name is unknown, ignores
checksum pinning, and disables TLS verification for its downloads. This module
resolves a model name (or an explicit local file) to a local path exactly once,
streams the download with byte-level progress, verifies an optional SHA-256 pin,
and records enough provenance for a result folder to identify the exact weights
that produced it.

Nothing here imports Cellpose, so the catalog and the downloader stay usable
from the CLI, the GUI, and the tests without the optional dependency installed.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .exceptions import (
    ModelDownloadError,
    ModelIntegrityError,
    ModelNotFoundError,
    OptionalDependencyError,
)

MODEL_DIR_ENV = "ORGANELLE_TRACE_MODEL_DIR"
CELLPOSE_MODEL_DIR_ENV = "CELLPOSE_LOCAL_MODELS_PATH"
MODEL_URL_ENV = "ORGANELLE_TRACE_MODEL_URL"
UPSTREAM_BASE_URL = "https://huggingface.co/mouseland/cellpose-sam/resolve/main/"

CHUNK_SIZE = 1024 * 1024
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_RETRIES = 2
CHECKSUM_CACHE_NAME = ".organelle_trace_checksums.json"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_PATH_SUFFIXES = {".pth", ".pt", ".pkl", ".ckpt", ".model"}


@dataclass(frozen=True)
class ModelSpec:
    """One selectable pretrained model, mirroring the names Cellpose accepts."""

    name: str
    display_name: str
    family: str
    backbone: str
    summary: str
    requires_dinov3: bool = False


# Keep this list in sync with ``cellpose.models.MODEL_NAMES``. The names are also
# the upstream weight filenames, so the download URL is simply ``base + name``.
# Verified against cellpose 4.2.1.1: MODEL_NAMES = [cpsam_v2, cpdino,
# cpdino-vitb, cpsam]. There is no "cpdino_v2" release; the v2 suffix belongs to
# cpsam_v2, and CPDINO is the DINOv3-based family.
MODEL_SPECS: tuple[ModelSpec, ...] = (
    ModelSpec(
        name="cpdino",
        display_name="CPDINO (DINOv3 ViT-L)",
        family="cpdino",
        backbone="DINOv3 ViT-L",
        summary="Newest general-purpose Cellpose model; needs the dinov3 package.",
        requires_dinov3=True,
    ),
    ModelSpec(
        name="cpdino-vitb",
        display_name="CPDINO (DINOv3 ViT-B)",
        family="cpdino",
        backbone="DINOv3 ViT-B",
        summary="Smaller CPDINO variant; lower memory, needs the dinov3 package.",
        requires_dinov3=True,
    ),
    ModelSpec(
        name="cpsam_v2",
        display_name="Cellpose-SAM v2",
        family="cpsam",
        backbone="SAM ViT-L",
        summary="Default model; SAM backbone, no extra dependency.",
    ),
    ModelSpec(
        name="cpsam",
        display_name="Cellpose-SAM v1",
        family="cpsam",
        backbone="SAM ViT-L",
        summary="Original Cellpose-SAM weights, kept for older comparisons.",
    ),
)

MODEL_CATALOG: dict[str, ModelSpec] = {spec.name: spec for spec in MODEL_SPECS}
DEFAULT_MODEL = "cpsam_v2"
DINOV3_HINT = "pip install git+https://github.com/facebookresearch/dinov3"


@dataclass(frozen=True)
class DownloadProgress:
    """One progress sample, emitted while weights are being downloaded."""

    model: str
    downloaded: int
    total: int | None
    rate_bytes_per_s: float = 0.0
    resumed_from: int = 0

    @property
    def fraction(self) -> float | None:
        if not self.total:
            return None
        return min(1.0, self.downloaded / self.total)

    @property
    def eta_seconds(self) -> float | None:
        if not self.total or self.rate_bytes_per_s <= 0:
            return None
        return max(0.0, (self.total - self.downloaded) / self.rate_bytes_per_s)


ProgressCallback = Callable[[DownloadProgress], None]


@dataclass(frozen=True)
class ModelResolution:
    """Where a model ended up, and how it got there."""

    requested: str
    path: Path
    size_bytes: int
    sha256: str
    spec: ModelSpec | None = None
    downloaded: bool = False

    @property
    def name(self) -> str:
        return self.spec.name if self.spec else self.requested

    def provenance(self) -> dict[str, object]:
        return {
            "requested": self.requested,
            "name": self.name,
            "path": str(self.path),
            "filename": self.path.name,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "downloaded_this_run": self.downloaded,
            "family": self.spec.family if self.spec else None,
            "backbone": self.spec.backbone if self.spec else None,
        }


@dataclass(frozen=True)
class ModelStatus:
    """Catalog entry plus local cache state, for ``organelle-trace models list``."""

    spec: ModelSpec
    path: Path
    cached: bool
    size_bytes: int | None = None


def format_bytes(value: float | int | None) -> str:
    if value is None:
        return "unknown"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def format_eta(seconds: float | None) -> str:
    if seconds is None or not (seconds == seconds) or seconds > 24 * 3600:
        return "--:--"
    minutes, secs = divmod(int(round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def normalize_checksum(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower().replace("sha256:", "")
    if not text:
        return None
    if not _HEX64.match(text):
        raise ValueError("expected_sha256 must be a 64-character hex digest")
    return text


def looks_like_path(value: str) -> bool:
    """True when a model value is meant as a file path rather than a name."""

    candidate = Path(str(value)).expanduser()
    if candidate.exists():
        return True
    text = str(value)
    if os.sep in text or (os.altsep and os.altsep in text):
        return True
    return candidate.suffix.lower() in _PATH_SUFFIXES


def default_model_directory() -> Path:
    """Resolution order: our override, Cellpose's override, Cellpose's default.

    Sharing Cellpose's directory means a model already downloaded by the
    Cellpose GUI is reused here (and vice versa) instead of being fetched twice.
    """

    for variable in (MODEL_DIR_ENV, CELLPOSE_MODEL_DIR_ENV):
        configured = os.environ.get(variable)
        if configured:
            return Path(configured).expanduser()
    return Path.home() / ".cellpose" / "models"


def model_directory(configured: str | Path | None = None) -> Path:
    if configured in (None, ""):
        return default_model_directory()
    return Path(str(configured)).expanduser()


def upstream_url(name: str) -> str:
    base = os.environ.get(MODEL_URL_ENV) or UPSTREAM_BASE_URL
    if "{name}" in base:
        return base.format(name=urllib.parse.quote(name))
    return base.rstrip("/") + "/" + urllib.parse.quote(name)


def model_spec(name: str) -> ModelSpec | None:
    return MODEL_CATALOG.get(str(name))


def catalog_names() -> list[str]:
    return [spec.name for spec in MODEL_SPECS]


def display_choices() -> list[str]:
    return [spec.display_name for spec in MODEL_SPECS]


def name_for_display(display: str) -> str:
    for spec in MODEL_SPECS:
        if spec.display_name == display:
            return spec.name
    return display


def backend_dependency_error(spec: ModelSpec | None) -> str | None:
    """Return an actionable message when a model's backbone package is missing.

    Kept separate from :func:`require_backend_dependency` so status listings can
    report the same verdict without raising.
    """

    if spec is None or not spec.requires_dinov3:
        return None
    if importlib.util.find_spec("dinov3") is not None:
        return None
    return (
        f"Model {spec.name!r} uses the {spec.backbone} backbone, but the dinov3 "
        f"package is not installed. Install it with: {DINOV3_HINT}"
    )


def require_backend_dependency(spec: ModelSpec | None) -> None:
    """Fail before a multi-gigabyte download if the backbone package is missing."""

    message = backend_dependency_error(spec)
    if message is not None:
        raise OptionalDependencyError(message)


def _load_checksum_cache(directory: Path) -> dict[str, dict[str, object]]:
    path = directory / CHECKSUM_CACHE_NAME
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _store_checksum_cache(directory: Path, cache: dict[str, dict[str, object]]) -> None:
    path = directory / CHECKSUM_CACHE_NAME
    try:
        path.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass


def sha256_file(path: str | Path, chunk_size: int = CHUNK_SIZE) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_sha256(path: str | Path, cache_directory: str | Path | None = None) -> str:
    """SHA-256 with an on-disk cache keyed by size and mtime.

    Hashing a 1 GB weight file is cheap but not free, and the same weights are
    hashed for every run that records provenance.
    """

    path = Path(path)
    directory = Path(cache_directory).expanduser() if cache_directory else path.parent
    stat = path.stat()
    key = path.name
    stamp = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    cache = _load_checksum_cache(directory)
    entry = cache.get(key)
    if isinstance(entry, dict) and entry.get("sha256") and all(
        entry.get(field) == stamp[field] for field in stamp
    ):
        return str(entry["sha256"])
    digest = sha256_file(path)
    cache[key] = {**stamp, "sha256": digest}
    _store_checksum_cache(directory, cache)
    return digest


def cached_model_path(name: str, directory: str | Path | None = None) -> Path | None:
    candidate = model_directory(directory) / name
    return candidate if candidate.is_file() else None


def list_models(directory: str | Path | None = None) -> list[ModelStatus]:
    target = model_directory(directory)
    statuses = []
    for spec in MODEL_SPECS:
        path = target / spec.name
        cached = path.is_file()
        statuses.append(
            ModelStatus(
                spec=spec,
                path=path,
                cached=cached,
                size_bytes=path.stat().st_size if cached else None,
            )
        )
    return statuses


def _open(url: str, timeout: float, offset: int = 0) -> tuple[object, int | None, int]:
    request = urllib.request.Request(url, headers={"User-Agent": "organelle-trace-core"})
    if offset:
        request.add_header("Range", f"bytes={offset}-")
    try:
        response = urllib.request.urlopen(request, timeout=timeout)  # noqa: S310
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ModelNotFoundError(
                f"Upstream has no weight file named {url.rsplit('/', 1)[-1]!r}. "
                f"Known models: {', '.join(catalog_names())}. "
                "Set segmentation.cellpose.model to a local .pth path for anything else."
            ) from exc
        raise ModelDownloadError(f"HTTP {exc.code} for {url}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise ModelDownloadError(
            f"Could not reach {url}: {exc.reason}. "
            "Check the network, or point segmentation.cellpose.model at a local file."
        ) from exc
    length_header = response.headers.get("Content-Length")
    total = int(length_header) if length_header and length_header.isdigit() else None
    status = getattr(response, "status", 200)
    if offset and status != 206:
        # The server ignored the Range header, so the partial file is useless.
        offset = 0
        total = total if total is not None else None
    return response, total, offset


def _stream(url: str, part: Path, name: str, progress: ProgressCallback | None, timeout: float) -> None:
    resumed_from = part.stat().st_size if part.exists() else 0
    response, total, offset = _open(url, timeout, offset=resumed_from if resumed_from else 0)
    if offset == 0 and resumed_from:
        part.unlink(missing_ok=True)
        resumed_from = 0
    if total is not None:
        total += offset
    received = offset
    started = time.monotonic()
    last_emit = 0.0
    if progress is not None:
        # Emit the starting point immediately so a resumed download shows its
        # offset even when the transfer finishes before the throttle interval.
        progress(
            DownloadProgress(
                model=name,
                downloaded=received,
                total=total,
                rate_bytes_per_s=0.0,
                resumed_from=resumed_from,
            )
        )
    mode = "ab" if offset else "wb"
    with response, part.open(mode) as handle:  # type: ignore[union-attr]
        while True:
            try:
                chunk = response.read(CHUNK_SIZE)  # type: ignore[union-attr]
            except (TimeoutError, OSError) as exc:
                raise ModelDownloadError(f"Transfer of {url} was interrupted: {exc}") from exc
            if not chunk:
                break
            handle.write(chunk)
            received += len(chunk)
            now = time.monotonic()
            if progress is not None and (now - last_emit >= 0.15 or received == total):
                last_emit = now
                rate = (received - offset) / max(now - started, 1e-6)
                progress(
                    DownloadProgress(
                        model=name,
                        downloaded=received,
                        total=total,
                        rate_bytes_per_s=rate,
                        resumed_from=resumed_from,
                    )
                )
    if total is not None and received < total:
        raise ModelDownloadError(
            f"Transfer of {url} ended at {format_bytes(received)} of {format_bytes(total)}"
        )


def _verify(path: Path, expected_sha256: str | None) -> str:
    digest = sha256_file(path)
    expected = normalize_checksum(expected_sha256)
    if expected and digest != expected:
        path.unlink(missing_ok=True)
        raise ModelIntegrityError(
            f"Checksum mismatch for {path.name}: expected {expected}, got {digest}. "
            "The partial download was deleted."
        )
    return digest


def download_model(
    name: str,
    directory: str | Path | None = None,
    progress: ProgressCallback | None = None,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    force: bool = False,
    expected_sha256: str | None = None,
) -> Path:
    """Download one model into the cache directory and return its final path.

    Downloads go to ``<name>.part`` and are moved into place only after the size
    and optional checksum are verified, so an interrupted run never leaves a
    truncated file that later looks cached. Retries resume from the byte offset
    already on disk when the server honours ``Range``.
    """

    if str(name) in {"", ".", ".."} or looks_like_path(str(name)):
        raise ModelNotFoundError(f"Not a remote model name: {name!r}")

    target_dir = model_directory(directory)
    destination = target_dir / str(name)
    if destination.is_file() and not force:
        return destination

    target_dir.mkdir(parents=True, exist_ok=True)
    part = destination.with_name(destination.name + ".part")
    if force:
        # A stale partial file may belong to a different upstream revision;
        # resuming onto it would produce a corrupt file when no pin is set.
        part.unlink(missing_ok=True)
    url = upstream_url(str(name))
    last_error: Exception | None = None
    for attempt in range(int(retries) + 1):
        try:
            _stream(url, part, str(name), progress, timeout)
            _verify(part, expected_sha256)
            os.replace(part, destination)
            if progress is not None:
                size = destination.stat().st_size
                progress(
                    DownloadProgress(
                        model=str(name), downloaded=size, total=size, rate_bytes_per_s=0.0
                    )
                )
            return destination
        except ModelNotFoundError:
            part.unlink(missing_ok=True)
            raise
        except ModelIntegrityError:
            part.unlink(missing_ok=True)
            raise
        except ModelDownloadError as exc:
            last_error = exc
            if attempt == int(retries):
                break
            time.sleep(min(2**attempt, 5))
    raise last_error if last_error else ModelDownloadError(f"Could not download {name!r}")


def ensure_model(
    value: str | Path,
    directory: str | Path | None = None,
    auto_download: bool = True,
    expected_sha256: str | None = None,
    progress: ProgressCallback | None = None,
    force_download: bool = False,
) -> ModelResolution:
    """Resolve a model name or path to a verified local file, inside or offline.

    Unlike Cellpose's own loader this never substitutes a different model: an
    unknown, missing, or unpinned-mismatched model raises instead of silently
    switching weights.
    """

    text = str(value).strip()
    if not text:
        raise ModelNotFoundError("No Cellpose model was configured")

    local = Path(text).expanduser()
    if local.is_file():
        spec = model_spec(local.name)
        # User-supplied files live outside our cache, so hash without leaving a
        # sidecar file next to them.
        digest = sha256_file(local)
        _check_pin(local, digest, expected_sha256)
        return ModelResolution(
            requested=text,
            path=local,
            size_bytes=local.stat().st_size,
            sha256=digest,
            spec=spec,
            downloaded=False,
        )
    if looks_like_path(text):
        raise ModelNotFoundError(
            f"Cellpose model file not found: {local}. "
            "Fix segmentation.cellpose.model or download the model first."
        )

    spec = model_spec(text)
    target_dir = model_directory(directory)
    destination = target_dir / text
    if destination.is_file() and not force_download:
        digest = file_sha256(destination, cache_directory=target_dir)
        _check_pin(destination, digest, expected_sha256)
        return ModelResolution(
            requested=text,
            path=destination,
            size_bytes=destination.stat().st_size,
            sha256=digest,
            spec=spec,
            downloaded=False,
        )

    if not auto_download:
        raise ModelNotFoundError(
            f"Model {text!r} is not cached in {target_dir} and automatic downloads are "
            f"disabled. Run `organelle-trace models download {text}` or set "
            "segmentation.cellpose.auto_download: true."
        )

    path = download_model(
        text,
        directory=target_dir,
        progress=progress,
        force=force_download,
        expected_sha256=expected_sha256,
    )
    digest = file_sha256(path, cache_directory=target_dir)
    return ModelResolution(
        requested=text,
        path=path,
        size_bytes=path.stat().st_size,
        sha256=digest,
        spec=spec,
        downloaded=True,
    )


def _check_pin(path: Path, digest: str, expected_sha256: str | None) -> None:
    expected = normalize_checksum(expected_sha256)
    if expected and digest != expected:
        raise ModelIntegrityError(
            f"Cached model {path.name} does not match the pinned SHA-256 "
            f"(expected {expected}, got {digest}). Delete it to download again."
        )


class TextProgress:
    """Single-line progress reporter for the CLI (no tqdm dependency)."""

    def __init__(self, stream=None, prefix: str = "model") -> None:
        import sys

        self.stream = stream or sys.stderr
        self.prefix = prefix
        self._last_length = 0
        self.width = 28

    def __call__(self, sample: DownloadProgress) -> None:
        fraction = sample.fraction
        filled = 0 if fraction is None else int(round(fraction * self.width))
        bar = "#" * filled + "-" * (self.width - filled)
        if fraction is None:
            percentage = "  ?%"
        else:
            percentage = f"{fraction * 100:5.1f}%"
        line = (
            f"{self.prefix} {sample.model}: [{bar}] {percentage} "
            f"{format_bytes(sample.downloaded)}"
            + (f"/{format_bytes(sample.total)}" if sample.total else "")
            + f" {format_bytes(sample.rate_bytes_per_s)}/s ETA {format_eta(sample.eta_seconds)}"
        )
        if sample.resumed_from:
            line += f" (resumed at {format_bytes(sample.resumed_from)})"
        padding = max(0, self._last_length - len(line))
        self.stream.write("\r" + line + " " * padding)
        self.stream.flush()
        self._last_length = len(line)
        if fraction == 1.0:
            self.finish()

    def finish(self) -> None:
        """End the progress line so later output starts on a fresh row."""

        if self._last_length:
            self.stream.write("\n")
            self.stream.flush()
            self._last_length = 0
