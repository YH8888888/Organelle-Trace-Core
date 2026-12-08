"""The Cellpose install button and the weight download must actually start."""

from __future__ import annotations

import http.server
import subprocess
import threading

import pytest

from organelle_trace.gui import (
    cellpose_install_command,
    console_python,
    install_cellpose_blocking,
)


def test_console_python_prefers_python_exe_over_pythonw(tmp_path, monkeypatch) -> None:
    pythonw = tmp_path / "pythonw.exe"
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    monkeypatch.setattr("organelle_trace.gui.sys.executable", str(pythonw))
    assert console_python() == str(python)
    command = cellpose_install_command()
    assert command[0] == str(python)
    assert command[-1] == "cellpose>=4.0"


def test_install_reports_when_pip_cannot_be_started(monkeypatch) -> None:
    def explode(*_args, **_kwargs):
        raise OSError("[WinError 6] The handle is invalid")

    monkeypatch.setattr("organelle_trace.gui.subprocess.run", explode)
    ok, message = install_cellpose_blocking()
    assert ok is False
    assert "could not be started" in message
    assert "handle is invalid" in message


def test_install_uses_the_next_pypi_index_when_the_first_fails(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(command)
        failed = len(calls) == 1

        class _Result:
            returncode = 1 if failed else 0
            stdout = "" if failed else "ok"
            stderr = "no such index" if failed else ""

        return _Result()

    monkeypatch.setattr("organelle_trace.gui.subprocess.run", fake_run)
    monkeypatch.setenv(
        "ORGANELLE_TRACE_PYPI_INDEXES",
        "https://pypi.org/simple,https://pypi.tuna.tsinghua.edu.cn/simple",
    )
    ok, message = install_cellpose_blocking()
    assert ok is True
    assert "pypi.tuna.tsinghua.edu.cn" in message
    assert calls[1][calls[1].index("--index-url") + 1].startswith("https://pypi.tuna")


def test_install_decodes_pip_output_without_raising(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        raw = b"\xff\xfe installed"
        text = raw.decode(kwargs["encoding"], kwargs["errors"])

        class _Result:
            returncode = 0
            stdout = text
            stderr = ""

        return _Result()

    monkeypatch.setattr("organelle_trace.gui.subprocess.run", fake_run)
    ok, message = install_cellpose_blocking()
    assert ok is True
    assert "installed" in message
    kwargs = captured["kwargs"]
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["errors"] == "replace"


def test_gui_redownload_contacts_the_server(tmp_path, monkeypatch) -> None:
    pytest.importorskip("tkinter")
    import tkinter as tk

    from organelle_trace.gui import OrganelleTraceApp

    payload = b"weights" * 2000
    hits: list[str] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            hits.append(self.path)
            name = self.path.rsplit("/", 1)[-1]
            if name != "cpsam_v2":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setenv("ORGANELLE_TRACE_MODEL_DIR", str(tmp_path))
    # A previous attempt left a real-looking file. Re-download must not no-op.
    (tmp_path / "cpsam_v2").write_bytes(b"stale-but-nonempty-weights")

    root = tk.Tk()
    root.withdraw()
    try:
        import organelle_trace.gui as gui_module

        gui_module.messagebox.showerror = lambda *_args, **_kwargs: None
        app = OrganelleTraceApp(root)
        assert app.download_button.cget("text") == "Re-download"
        app._download_selected_model()

        def stop() -> None:
            root.quit()

        root.after(3000, stop)
        root.mainloop()
        assert hits, "Re-download returned the cached file and never opened a connection"
        assert (tmp_path / "cpsam_v2").read_bytes() == payload
        assert "ready" in app.vars["status"].get()
    finally:
        root.destroy()
        server.shutdown()
        server.server_close()
