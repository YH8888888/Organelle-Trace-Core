from __future__ import annotations

import importlib.util

import pytest

from organelle_trace.model_manager import backend_dependency_error, model_spec


def test_backend_dependency_error_never_raises() -> None:
    """The listing path needs the verdict without an exception."""

    assert backend_dependency_error(model_spec("cpsam_v2")) is None
    assert backend_dependency_error(model_spec("cpsam")) is None
    assert backend_dependency_error(None) is None

    message = backend_dependency_error(model_spec("cpdino"))
    if importlib.util.find_spec("dinov3") is None:
        assert message is not None
        assert "dinov3" in message
        # The hint has to be copy-pasteable, not just a package name.
        assert "organelle_trace.dinov3_setup" in message
    else:
        assert message is None


def test_models_list_marks_cached_models_that_cannot_run(tmp_path, capsys) -> None:
    from organelle_trace.cli import _models_list

    assert _models_list(tmp_path) == 0
    output = capsys.readouterr().out
    assert "cpsam_v2" in output

    blocked = importlib.util.find_spec("dinov3") is None
    if blocked:
        # A downloaded weight file that cannot load must not look ready.
        assert "unusable" in output
        assert "Missing dependency" in output
    else:
        assert "unusable" not in output


def test_models_list_reports_cached_state(tmp_path, capsys) -> None:
    from organelle_trace.cli import _models_list

    (tmp_path / "cpsam_v2").write_bytes(b"x" * 8)
    _models_list(tmp_path)
    output = capsys.readouterr().out
    line = next(row for row in output.splitlines() if row.startswith("cpsam_v2"))
    assert "incomplete" in line
