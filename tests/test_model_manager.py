from __future__ import annotations

import hashlib
import http.server
import io
import threading
from pathlib import Path

import pytest

from organelle_trace.config import load_config
from organelle_trace.exceptions import (
    ConfigurationError,
    ModelDownloadError,
    ModelIntegrityError,
    ModelNotFoundError,
    OptionalDependencyError,
)
from organelle_trace.model_manager import (
    DEFAULT_MODEL,
    MODEL_CATALOG,
    MODEL_SPECS,
    DownloadProgress,
    TextProgress,
    cache_is_usable,
    cached_model_path,
    catalog_names,
    default_model_directory,
    download_model,
    ensure_model,
    file_sha256,
    format_bytes,
    list_models,
    looks_like_path,
    model_directory,
    model_spec,
    model_urls,
    require_backend_dependency,
    sha256_file,
)
from organelle_trace.segmentation import resolve_cellpose_model

PAYLOAD = bytes(range(256)) * 40
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()


class _Handler(http.server.BaseHTTPRequestHandler):
    payload = PAYLOAD
    requests: list[dict[str, str]] = []

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self.__class__.requests.append(dict(self.headers))
        if self.path.rsplit("/", 1)[-1] != "cpsam_v2":
            self.send_error(404, "not found")
            return
        data = self.__class__.payload
        header = self.headers.get("Range")
        start = 0
        if header and header.startswith("bytes="):
            start = int(header.split("=", 1)[1].split("-", 1)[0] or 0)
        body = data[start:]
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(body)))
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture()
def weight_server(monkeypatch, tmp_path):
    _Handler.payload = PAYLOAD
    _Handler.requests = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path / "models"))
    try:
        yield server, _Handler
    finally:
        server.shutdown()
        server.server_close()


def _write_config(path: Path, cellpose: dict) -> Path:
    path.write_text(
        "input:\n  axes: TCYX\n"
        "segmentation:\n  backend: cellpose\n  cellpose:\n"
        + "".join(f"    {key}: {value}\n" for key, value in cellpose.items()),
        encoding="utf-8",
    )
    return path


def test_catalog_matches_upstream_cellpose_names() -> None:
    assert set(catalog_names()) == {"cpsam_v2", "cpdino", "cpdino-vitb", "cpsam"}
    assert DEFAULT_MODEL in MODEL_CATALOG
    assert all(spec.name == spec.name.lower() for spec in MODEL_SPECS)


def test_default_model_directory_precedence(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("ORGANELLE_TRACE_MODEL_DIR", raising=False)
    monkeypatch.delenv("CELLPOSE_LOCAL_MODELS_PATH", raising=False)
    assert default_model_directory() == Path.home() / ".cellpose" / "models"
    monkeypatch.setenv("CELLPOSE_LOCAL_MODELS_PATH", str(tmp_path / "cellpose"))
    assert default_model_directory() == tmp_path / "cellpose"
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path / "own"))
    assert default_model_directory() == tmp_path / "own"
    assert model_directory(tmp_path / "explicit") == tmp_path / "explicit"


def test_looks_like_path_distinguishes_names_from_paths() -> None:
    assert not looks_like_path("cpsam_v2")
    assert not looks_like_path("cpdino-vitb")
    assert looks_like_path("weights/custom.pth")
    assert looks_like_path("./local")
    assert looks_like_path("/abs/model.pt")


def test_download_streams_and_reports_progress(weight_server) -> None:
    _, handler = weight_server
    samples: list[DownloadProgress] = []
    path = download_model("cpsam_v2", progress=samples.append)

    assert path.read_bytes() == PAYLOAD
    assert not path.with_name(path.name + ".part").exists()
    assert samples, "progress callback was never called"
    assert samples[0].downloaded == 0
    downloaded = [sample.downloaded for sample in samples]
    assert downloaded == sorted(downloaded)
    assert samples[-1].fraction == 1.0
    assert any("Range" not in headers for headers in handler.requests)


def test_download_resumes_from_partial_file(weight_server, tmp_path) -> None:
    _, handler = weight_server
    models = tmp_path / "models"
    models.mkdir(parents=True, exist_ok=True)
    partial = models / "cpsam_v2.part"
    partial.write_bytes(PAYLOAD[:1000])

    samples: list[DownloadProgress] = []
    path = download_model("cpsam_v2", progress=samples.append)

    assert path.read_bytes() == PAYLOAD
    assert samples[0].resumed_from == 1000
    assert samples[0].downloaded == 1000
    assert any(headers.get("Range") == "bytes=1000-" for headers in handler.requests)


def test_download_unknown_model_lists_catalog(weight_server) -> None:
    with pytest.raises(ModelNotFoundError) as caught:
        download_model("cpdino_v2")
    message = str(caught.value)
    assert "cpdino_v2" in message
    assert "cpsam_v2" in message and "cpdino" in message


def test_download_rejects_bad_checksum_and_cleans_up(weight_server, tmp_path) -> None:
    with pytest.raises(ModelIntegrityError):
        download_model("cpsam_v2", expected_sha256="0" * 64)
    models = tmp_path / "models"
    assert not (models / "cpsam_v2").exists()
    assert not (models / "cpsam_v2.part").exists()


def test_download_honours_pinned_checksum(weight_server) -> None:
    path = download_model("cpsam_v2", expected_sha256=PAYLOAD_SHA.upper())
    assert sha256_file(path) == PAYLOAD_SHA


def test_ensure_model_uses_local_file_without_network(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_URL", "http://127.0.0.1:1/")
    local = tmp_path / "weights" / "cpsam_v2"
    local.parent.mkdir()
    local.write_bytes(PAYLOAD)

    resolution = ensure_model(str(local))
    assert resolution.path == local
    assert resolution.downloaded is False
    assert resolution.size_bytes == len(PAYLOAD)
    assert resolution.sha256 == PAYLOAD_SHA
    assert resolution.spec is not None and resolution.spec.name == "cpsam_v2"
    provenance = resolution.provenance()
    assert provenance["sha256"] == PAYLOAD_SHA
    assert provenance["filename"] == "cpsam_v2"


def test_ensure_model_missing_local_file_is_not_a_download(tmp_path) -> None:
    with pytest.raises(ModelNotFoundError) as caught:
        ensure_model(str(tmp_path / "nope.pth"))
    assert "not found" in str(caught.value)


def test_ensure_model_without_download_permission(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path / "models"))
    with pytest.raises(ModelNotFoundError) as caught:
        ensure_model("cpsam_v2", auto_download=False)
    assert "organelle-trace models download" in str(caught.value)


def test_cached_model_pin_mismatch_raises(tmp_path) -> None:
    models = tmp_path / "models"
    models.mkdir()
    (models / "cpsam_v2").write_bytes(PAYLOAD)
    with pytest.raises(ModelIntegrityError):
        ensure_model(
            "cpsam_v2", directory=models, expected_sha256="1" * 64, auto_download=False
        )
    resolution = ensure_model("cpsam_v2", directory=models, auto_download=False)
    assert resolution.downloaded is False
    assert resolution.sha256 == PAYLOAD_SHA


def test_sha256_is_cached_by_size_and_mtime(tmp_path, monkeypatch) -> None:
    target = tmp_path / "weights"
    target.mkdir()
    (target / "cpsam_v2").write_bytes(PAYLOAD)
    first = file_sha256(target / "cpsam_v2")
    assert (target / ".organelle_trace_checksums.json").is_file()

    def explode(*_args, **_kwargs):
        raise AssertionError("cached hash should not be recomputed")

    monkeypatch.setattr("organelle_trace.model_manager.sha256_file", explode)
    assert file_sha256(target / "cpsam_v2") == first


def test_list_models_reports_cache_state(tmp_path) -> None:
    models = tmp_path / "models"
    models.mkdir()
    (models / "cpdino").write_bytes(PAYLOAD)
    statuses = {status.spec.name: status for status in list_models(models)}
    # A few kilobytes is not the published checkpoint, so it must not look ready.
    assert statuses["cpdino"].cached is False
    assert statuses["cpdino"].incomplete is True
    assert statuses["cpdino"].size_bytes == len(PAYLOAD)
    assert statuses["cpsam_v2"].cached is False
    assert statuses["cpsam_v2"].size_bytes is None


def test_config_validation_rejects_unknown_model(tmp_path) -> None:
    config = _write_config(tmp_path / "bad.yaml", {"model": "cpdino_v2"})
    with pytest.raises(ConfigurationError) as caught:
        load_config(config)
    assert "allow_unknown_model" in str(caught.value)


def test_config_validation_allows_upstream_name_opt_in(tmp_path) -> None:
    config = _write_config(
        tmp_path / "ok.yaml", {"model": "cpdino_v2", "allow_unknown_model": True}
    )
    loaded = load_config(config)
    assert loaded["segmentation"]["cellpose"]["model"] == "cpdino_v2"


def test_config_validation_rejects_bad_checksum_and_bool(tmp_path) -> None:
    config = _write_config(tmp_path / "sha.yaml", {"expected_sha256": "nothex"})
    with pytest.raises(ConfigurationError):
        load_config(config)
    config = _write_config(tmp_path / "bool.yaml", {"auto_download": '"yes"'})
    with pytest.raises(ConfigurationError):
        load_config(config)


def test_auto_download_false_blocks_cellpose_resolution(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path / "models"))
    config = _write_config(
        tmp_path / "offline.yaml", {"model": "cpsam_v2", "auto_download": False}
    )
    loaded = load_config(config)
    with pytest.raises(ModelNotFoundError):
        resolve_cellpose_model(loaded)


def test_resolve_cellpose_model_uses_cached_file(tmp_path, monkeypatch) -> None:
    models = tmp_path / "models"
    models.mkdir()
    (models / "cpsam_v2").write_bytes(PAYLOAD)
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(models))
    config = _write_config(
        tmp_path / "cached.yaml", {"model": "cpsam_v2", "auto_download": False}
    )
    resolution = resolve_cellpose_model(load_config(config))
    assert resolution.path == models / "cpsam_v2"
    assert resolution.downloaded is False


def test_dinov3_models_require_backbone_package() -> None:
    import importlib.util

    if importlib.util.find_spec("dinov3") is not None:
        pytest.skip("dinov3 is installed in this environment")
    with pytest.raises(OptionalDependencyError) as caught:
        require_backend_dependency(model_spec("cpdino"))
    assert "dinov3" in str(caught.value)
    require_backend_dependency(model_spec("cpsam_v2"))  # must not raise


def test_text_progress_renders_single_line() -> None:
    stream = io.StringIO()
    reporter = TextProgress(stream=stream, prefix="download")
    reporter(DownloadProgress(model="cpdino", downloaded=512 * 1024, total=1024 * 1024, rate_bytes_per_s=1024 * 1024))
    line = stream.getvalue()
    assert "download cpdino" in line
    assert "50.0%" in line
    assert "MB/s" in line
    assert "\r" in line


def test_format_bytes_units() -> None:
    assert format_bytes(0) == "0 B"
    assert format_bytes(1024) == "1.0 KB"
    assert format_bytes(1024**3) == "1.0 GB"
    assert format_bytes(None) == "unknown"


def test_download_error_when_unreachable(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_URL", "http://127.0.0.1:9/")
    with pytest.raises((ModelDownloadError, ModelNotFoundError)) as caught:
        download_model("cpsam_v2", retries=0, timeout=1.0)
    assert caught.value


def test_cached_model_path_only_returns_existing(tmp_path) -> None:
    assert cached_model_path("cpsam_v2", tmp_path) is None
    (tmp_path / "cpsam_v2").write_bytes(b"x")
    assert cached_model_path("cpsam_v2", tmp_path) == tmp_path / "cpsam_v2"


def test_model_urls_honor_hf_endpoint_and_keep_explicit_url_exclusive(monkeypatch) -> None:
    monkeypatch.delenv("ORGANELLE_TRACE_MODEL_URL", raising=False)
    monkeypatch.setenv("HF_ENDPOINT", "https://hf-mirror.com")
    urls = model_urls("cpsam_v2")
    assert urls[0] == "https://hf-mirror.com/mouseland/cellpose-sam/resolve/main/cpsam_v2"
    assert urls[1] == "https://huggingface.co/mouseland/cellpose-sam/resolve/main/cpsam_v2"
    assert urls.count(urls[0]) == 1

    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_URL", "http://127.0.0.1:9/{name}")
    assert model_urls("cpsam_v2") == ["http://127.0.0.1:9/cpsam_v2"]


def test_download_falls_back_when_the_first_host_never_connects(weight_server, monkeypatch) -> None:
    server, _handler = weight_server
    live = f"http://127.0.0.1:{server.server_port}/{{name}}"
    monkeypatch.setattr(
        "organelle_trace.model_manager.model_urls",
        lambda name: ["http://127.0.0.1:9/" + name, live.format(name=name)],
    )
    path = download_model("cpsam_v2", retries=0, timeout=1.0)
    assert path.read_bytes() == PAYLOAD


def test_download_rejects_error_page_and_does_not_cache_it(tmp_path, monkeypatch) -> None:
    class _Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = b"<html><body>blocked</body></html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Page)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path / "models"))
    try:
        with pytest.raises(ModelDownloadError) as caught:
            download_model("cpsam_v2", retries=0, timeout=5)
    finally:
        server.shutdown()
        server.server_close()
    message = str(caught.value)
    assert "web page" in message
    assert "HF_ENDPOINT" in message
    assert not (tmp_path / "models" / "cpsam_v2").exists()
    assert not (tmp_path / "models" / "cpsam_v2.part").exists()


def test_empty_or_html_cache_is_not_treated_as_downloaded(weight_server, tmp_path) -> None:
    models = tmp_path / "models"
    models.mkdir()
    stub = models / "cpsam_v2"
    stub.write_text("<html>blocked</html>", encoding="utf-8")
    assert cache_is_usable(stub) is False
    resolution = ensure_model("cpsam_v2", directory=models, auto_download=True)
    assert resolution.downloaded is True
    assert resolution.path.read_bytes() == PAYLOAD

    empty = models / "cpsam"
    empty.write_bytes(b"")
    statuses = {status.spec.name: status for status in list_models(models)}
    assert statuses["cpsam"].cached is False
    assert statuses["cpsam"].incomplete is True


def test_unusable_cache_without_permission_explains_why(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path / "models"))
    models = tmp_path / "models"
    models.mkdir()
    (models / "cpsam_v2").write_bytes(b"")
    with pytest.raises(ModelNotFoundError) as caught:
        ensure_model("cpsam_v2", auto_download=False)
    assert "0 bytes" in str(caught.value)
    assert "stub" in str(caught.value)
    assert "--force" in str(caught.value)


def test_pipeline_provenance_shape(tmp_path, monkeypatch) -> None:
    models = tmp_path / "models"
    models.mkdir()
    (models / "cpsam_v2").write_bytes(PAYLOAD)
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(models))
    resolution = ensure_model("cpsam_v2", auto_download=False)
    provenance = resolution.provenance()
    assert set(provenance) == {
        "requested",
        "name",
        "path",
        "filename",
        "size_bytes",
        "sha256",
        "downloaded_this_run",
        "family",
        "backbone",
    }
    assert provenance["backbone"] == "SAM ViT-L"
