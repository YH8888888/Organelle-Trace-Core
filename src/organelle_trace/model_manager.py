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
import sys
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
# Comma-separated base URLs. When set, this replaces the default chain.
# ORGANELLE_TRACE_MODEL_URL remains a single exclusive URL (used by tests).
MODEL_URLS_ENV = "ORGANELLE_TRACE_MODEL_URLS"
HF_ENDPOINT_ENV = "HF_ENDPOINT"
UPSTREAM_BASE_URL = "https://huggingface.co/mouseland/cellpose-sam/resolve/main/"
# This host does not redirect to the huggingface.co website. From this network
# it 302s straight to Hugging Face's file CDN (us.aws.cdn.hf.co) and the body
# is the real checkpoint. It is not an independent copy of the file.
SUFY_BASE_URL = "https://hf-cdn.sufy.com/mouseland/cellpose-sam/resolve/main/"
# hf-mirror.com often answers 308 back to huggingface.co. It is last, and a
# redirect onto a host that already failed is not followed.
MIRROR_BASE_URL = "https://hf-mirror.com/mouseland/cellpose-sam/resolve/main/"
MIRROR_HINT = (
    "If huggingface.co is blocked or the connection never starts, set "
    "HF_ENDPOINT=https://hf-mirror.com (or ORGANELLE_TRACE_MODEL_URL to a base "
    "URL) and retry. You can also download the file in a browser and set "
    "segmentation.cellpose.model to that local path."
)
# A real catalog weight is hundreds of megabytes. Anything smaller that we just
# fetched is an error page or a truncated redirect body, not a checkpoint.
MIN_DOWNLOAD_BYTES = 1024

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
    # Published file size and SHA-256 (x-linked-etag on the Hugging Face
    # resolve URL; cpsam_v2 was also hashed locally). A much smaller file is a
    # failed download, not a checkpoint — treating it as cached makes the next
    # run "finish" instantly and then fail to load.
    size_bytes: int | None = None
    sha256: str | None = None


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
        size_bytes=1_213_987_717,
        sha256="fad0dda262554922da1c5ab0e0004b00c1b14b8a48bea6781b89222567577573",
    ),
    ModelSpec(
        name="cpdino-vitb",
        display_name="CPDINO (DINOv3 ViT-B)",
        family="cpdino",
        backbone="DINOv3 ViT-B",
        summary="Smaller CPDINO variant; lower memory, needs the dinov3 package.",
        requires_dinov3=True,
        size_bytes=343_599_997,
        sha256="3ed4c06a3963ab13ff377d4e2957174aaaf637434eb031ae9931fcbfaf9a217f",
    ),
    ModelSpec(
        name="cpsam_v2",
        display_name="Cellpose-SAM v2",
        family="cpsam",
        backbone="SAM ViT-L",
        summary="Default model; SAM backbone, no extra dependency.",
        size_bytes=1_233_586_851,
        sha256="0f1cc3f7ecdd8a037a57c6c48d9d8921391be4cbce3fa9f13c3e3a2e1253c667",
    ),
    ModelSpec(
        name="cpsam",
        display_name="Cellpose-SAM v1",
        family="cpsam",
        backbone="SAM ViT-L",
        summary="Original Cellpose-SAM weights, kept for older comparisons.",
        size_bytes=1_233_587_898,
        sha256="e1440429eb384f95afe32bcba6510f90d518eaedc917ede549bed6804004abe2",
    ),
)

MODEL_CATALOG: dict[str, ModelSpec] = {spec.name: spec for spec in MODEL_SPECS}
DEFAULT_MODEL = "cpsam_v2"
DINOV3_HINT = "python -m organelle_trace.dinov3_setup"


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
    # A file is present but empty or is an HTML error page, so it cannot be loaded.
    incomplete: bool = False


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


def _join_model_url(base: str, name: str) -> str:
    quoted = urllib.parse.quote(name)
    if "{name}" in base:
        return base.format(name=quoted)
    return base.rstrip("/") + "/" + quoted


def _endpoint_model_url(endpoint: str, name: str) -> str:
    """Turn ``HF_ENDPOINT`` (a site root, or a full base) into one weight URL."""

    text = endpoint.strip().rstrip("/")
    if "{name}" in text or text.endswith("/resolve/main"):
        return _join_model_url(text, name)
    return f"{text}/mouseland/cellpose-sam/resolve/main/{urllib.parse.quote(name)}"


def model_urls(name: str) -> list[str]:
    """URLs to try, in order.

    ``ORGANELLE_TRACE_MODEL_URL`` is exclusive: tests and explicit mirrors must
    not silently fall through to the public internet. Otherwise try
    ``HF_ENDPOINT`` (the standard Hugging Face mirror variable), then the
    official host, then hf-mirror.com.
    """

    explicit = os.environ.get(MODEL_URL_ENV)
    if explicit:
        return [_join_model_url(explicit, name)]
    chain = os.environ.get(MODEL_URLS_ENV)
    if chain:
        bases = [part.strip() for part in chain.split(",") if part.strip()]
        if bases:
            return [_join_model_url(base, name) for base in bases]
    urls: list[str] = []
    endpoint = (os.environ.get(HF_ENDPOINT_ENV) or "").strip()
    if endpoint:
        urls.append(_endpoint_model_url(endpoint, name))
    urls.append(_join_model_url(UPSTREAM_BASE_URL, name))
    urls.append(_join_model_url(SUFY_BASE_URL, name))
    urls.append(_join_model_url(MIRROR_BASE_URL, name))
    deduped: list[str] = []
    for url in urls:
        if url not in deduped:
            deduped.append(url)
    return deduped


def upstream_url(name: str) -> str:
    """First URL that a download will try."""

    return model_urls(name)[0]


def _read_head(path: Path, count: int = 64) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(count)
    except OSError:
        return b""


def _is_html_bytes(head: bytes) -> bool:
    stripped = head.lstrip().lower()
    return stripped.startswith((b"<!doctype", b"<html", b"<?xml"))


def cache_is_usable(path: Path) -> bool:
    """False for a missing, empty, or HTML file sitting where weights should be.

    A failed or blocked download used to leave a tiny file that every later
    attempt treated as a finished cache, so the real download never started.
    """

    try:
        if not path.is_file() or path.stat().st_size <= 0:
            return False
    except OSError:
        return False
    return not _is_html_bytes(_read_head(path))


def catalog_cache_is_ready(path: Path, spec: ModelSpec | None) -> bool:
    """True when a catalog file is large enough to be the published checkpoint.

    A blocked DINOv3 or Cellpose download often leaves a few-kilobyte error
    page or Git LFS pointer. The next run then returns immediately, reports
    the model as ready, and fails when the file is loaded.
    """

    if not cache_is_usable(path):
        return False
    if spec is None or not spec.size_bytes:
        return True
    # An exclusive ORGANELLE_TRACE_MODEL_URL is a private or test source whose
    # files are not the published release.
    if os.environ.get(MODEL_URL_ENV):
        return True
    try:
        size = path.stat().st_size
    except OSError:
        return False
    # Under 1% of the release (and under 8 MB) is an error page or LFS pointer.
    return size >= min(spec.size_bytes // 100, 8_000_000)


def _reject_bad_download(path: Path, name: str, url: str) -> None:
    """Delete a payload that cannot be a Cellpose checkpoint."""

    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ModelDownloadError(f"Downloaded file for {name} disappeared: {exc}") from exc
    head = _read_head(path)
    if _is_html_bytes(head) or size < MIN_DOWNLOAD_BYTES:
        path.unlink(missing_ok=True)
        kind = "a web page" if _is_html_bytes(head) else f"only {format_bytes(size)}"
        raise ModelDownloadError(
            f"Download of {name!r} from {url} returned {kind}, not model weights. "
            "The host is probably blocked or returned an error page. "
            + MIRROR_HINT
        )


def model_spec(name: str) -> ModelSpec | None:
    return MODEL_CATALOG.get(str(name))


def catalog_names() -> list[str]:
    return [spec.name for spec in MODEL_SPECS]


def choice_label(spec: ModelSpec) -> str:
    """Dropdown text. The catalog id keeps two similar display names distinct."""

    return f"{spec.name} — {spec.display_name}"


def display_choices() -> list[str]:
    return list(dict.fromkeys(choice_label(spec) for spec in MODEL_SPECS))


def name_for_display(display: str) -> str:
    text = str(display).strip()
    if text in MODEL_CATALOG:
        return text
    head = text.split("—", 1)[0].strip()
    if head in MODEL_CATALOG:
        return head
    for spec in MODEL_SPECS:
        if spec.display_name == text or choice_label(spec) == text:
            return spec.name
    return text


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
        present = path.is_file()
        ready = catalog_cache_is_ready(path, spec) if present else False
        statuses.append(
            ModelStatus(
                spec=spec,
                path=path,
                cached=ready,
                size_bytes=path.stat().st_size if present else None,
                incomplete=present and not ready,
            )
        )
    return statuses


def _open(
    url: str,
    timeout: float,
    offset: int = 0,
    reject_hosts: frozenset[str] = frozenset(),
) -> tuple[object, int | None, int]:
    request = urllib.request.Request(url, headers={"User-Agent": "organelle-trace-core"})
    if offset:
        request.add_header("Range", f"bytes={offset}-")

    class _Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
            host = (urllib.parse.urlparse(newurl).hostname or "").lower()
            # hf-mirror.com answers 308 to huggingface.co from outside China.
            # Following that redirect retries a host that has already failed.
            if host in reject_hosts:
                return None
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(_Redirect)
    try:
        response = opener.open(request, timeout=timeout)  # noqa: S310
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ModelNotFoundError(
                f"Upstream has no weight file named {url.rsplit('/', 1)[-1]!r} at {url}. "
                f"Known models: {', '.join(catalog_names())}. "
                "Set segmentation.cellpose.model to a local .pth path for anything else."
            ) from exc
        raise ModelDownloadError(f"HTTP {exc.code} for {url}: {exc.reason}. {MIRROR_HINT}") from exc
    except urllib.error.URLError as exc:
        raise ModelDownloadError(
            f"Could not reach {url}: {exc.reason}. {MIRROR_HINT}"
        ) from exc
    except (TimeoutError, OSError) as exc:
        raise ModelDownloadError(
            f"Could not start the download from {url}: {exc}. {MIRROR_HINT}"
        ) from exc
    length_header = response.headers.get("Content-Length")
    total = int(length_header) if length_header and length_header.isdigit() else None
    status = getattr(response, "status", 200)
    if offset and status != 206:
        # The server ignored the Range header, so the partial file is useless.
        offset = 0
        total = total if total is not None else None
    return response, total, offset


def _stream(
    url: str,
    part: Path,
    name: str,
    progress: ProgressCallback | None,
    timeout: float,
    reject_hosts: frozenset[str] = frozenset(),
) -> None:
    resumed_from = part.stat().st_size if part.exists() else 0
    if progress is not None:
        # Emit before the socket opens. A blocked host otherwise looks like the
        # download was never started: the bar stays at zero with no message.
        progress(
            DownloadProgress(
                model=name,
                downloaded=resumed_from,
                total=None,
                rate_bytes_per_s=0.0,
                resumed_from=resumed_from,
            )
        )
    response, total, offset = _open(
        url,
        timeout,
        offset=resumed_from if resumed_from else 0,
        reject_hosts=reject_hosts,
    )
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
    # An empty file or a saved error page must not count as "already downloaded",
    # or every later attempt returns immediately and the real transfer never starts.
    spec = model_spec(str(name))
    if destination.is_file() and not force and catalog_cache_is_ready(destination, spec):
        return destination

    target_dir.mkdir(parents=True, exist_ok=True)
    part = destination.with_name(destination.name + ".part")
    if force:
        # A stale partial file may belong to a different upstream revision;
        # resuming onto it would produce a corrupt file when no pin is set.
        # A bad final file is replaced only after the new download verifies.
        part.unlink(missing_ok=True)

    urls = model_urls(str(name))
    # Published size and checksum apply to the public mirrors. An explicit
    # ORGANELLE_TRACE_MODEL_URL may serve a fixture instead.
    check_release = spec is not None and not os.environ.get(MODEL_URL_ENV)
    pin = expected_sha256 or (spec.sha256 if check_release else None)
    errors: list[str] = []
    failed_hosts: set[str] = set()
    for index, url in enumerate(urls):
        if index:
            # Bytes from a failed host must not be resumed onto the next one.
            part.unlink(missing_ok=True)
        for attempt in range(int(retries) + 1):
            try:
                _stream(url, part, str(name), progress, timeout, frozenset(failed_hosts))
                _reject_bad_download(part, str(name), url)
                if (
                    check_release
                    and spec is not None
                    and spec.size_bytes
                    and part.stat().st_size != spec.size_bytes
                ):
                    got = part.stat().st_size
                    part.unlink(missing_ok=True)
                    raise ModelIntegrityError(
                        f"{url} returned {got} bytes; {name} is {spec.size_bytes} bytes. "
                        "Refusing the file so a stub cannot be cached as a finished model."
                    )
                digest = _verify(part, pin)
                os.replace(part, destination)
                print(
                    f"Downloaded {name} from {url} "
                    f"({format_bytes(destination.stat().st_size)}, sha256={digest})",
                    file=sys.stderr,
                )
                if progress is not None:
                    size = destination.stat().st_size
                    progress(
                        DownloadProgress(
                            model=str(name), downloaded=size, total=size, rate_bytes_per_s=0.0
                        )
                    )
                return destination
            except ModelNotFoundError as exc:
                part.unlink(missing_ok=True)
                if index == len(urls) - 1:
                    raise
                errors.append(str(exc))
                break
            except ModelIntegrityError as exc:
                part.unlink(missing_ok=True)
                errors.append(str(exc))
                if index == len(urls) - 1:
                    raise
                break
            except ModelDownloadError as exc:
                host = (urllib.parse.urlparse(url).hostname or "").lower()
                if host:
                    failed_hosts.add(host)
                errors.append(str(exc))
                text = str(exc)
                # A host that never connects, or that returns an error page, will
                # not start working on the next retry. Move on so a mirror is
                # tried before the user has waited through every timeout.
                give_up_host = (
                    "Could not reach " in text
                    or "Could not start the download" in text
                    or "not model weights" in text
                )
                if (give_up_host and index < len(urls) - 1) or attempt == int(retries):
                    break
                time.sleep(min(2**attempt, 5))
    detail = "\n".join(f"- {item}" for item in errors) if errors else "no host responded"
    raise ModelDownloadError(
        f"Could not download {name!r}. The transfer never finished.\n{detail}\n{MIRROR_HINT}"
    )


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
        usable = cache_is_usable(destination)
        ready = (
            catalog_cache_is_ready(destination, spec)
            if spec is not None and spec.size_bytes
            else usable
        )
        # auto_download false means "use the file I put here", including a
        # tiny stand-in in tests. auto_download true must not treat a stub as
        # finished: that is the download that completes instantly and then
        # cannot be loaded.
        if ready or (usable and not auto_download):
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
            size = destination.stat().st_size if destination.is_file() else 0
            expected = spec.size_bytes if spec is not None else None
            raise ModelNotFoundError(
                f"Cached file {destination} is {size} bytes"
                + (f"; the published {text} file is {expected} bytes" if expected else "")
                + ". It is empty, an HTML page, or a failed-download stub, and "
                "automatic downloads are disabled. Delete it, or run "
                f"`organelle-trace models download {text} --force`."
            )

    if not auto_download and not force_download:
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
