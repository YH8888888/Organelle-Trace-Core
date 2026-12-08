from __future__ import annotations

import hashlib
import io
import os
import zipfile

import pytest

from organelle_trace.dinov3_setup import BACKBONES_SHA256, Dinov3InstallError, verify_dinov3_zip


def _zip_with(backbones: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("dinov3-main/dinov3/__init__.py", "")
        archive.writestr("dinov3-main/dinov3/hub/utils.py", "x = 1\n")
        archive.writestr("dinov3-main/dinov3/hub/backbones.py", backbones)
        archive.writestr("dinov3-main/README.md", os.urandom(1_100_000))
    return buffer.getvalue()


def test_short_or_non_zip_source_is_rejected() -> None:
    with pytest.raises(Dinov3InstallError, match="not the dinov3 tree"):
        verify_dinov3_zip(b"<html>blocked</html>")
    with pytest.raises(Dinov3InstallError):
        verify_dinov3_zip(b"PK" + b"\x00" * 2_000_000)


def test_mirror_must_match_github_backbones_hash() -> None:
    good = b"print('dinov3 backbone')\n"
    payload = _zip_with(good)
    assert len(payload) >= 1_000_000
    digest = hashlib.sha256(good).hexdigest()
    verify_dinov3_zip(payload, expected_backbones_sha256=digest)
    with pytest.raises(Dinov3InstallError, match="SHA-256"):
        verify_dinov3_zip(payload, expected_backbones_sha256="0" * 64)
    assert BACKBONES_SHA256 != "PENDING"
