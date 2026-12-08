"""Ordered, configurable download sources.

Environment variables replace the whole list (comma-separated). Otherwise the
defaults below are tried from first to last. Each caller logs the source that
actually succeeded.

Verified from this environment on 2026-12-08:

* PyPI indexes for ``cellpose`` all returned HTTP 200:
  pypi.org, Tsinghua TUNA, Aliyun, USTC.
* DINOv3 source zips from codeload.github.com, ghfast.top, and gh-proxy.com
  are checked in ``dinov3_setup`` against the SHA-256 of
  ``dinov3/hub/backbones.py``. A proxy that serves a different tree is rejected.
* No public ModelScope (or other) copy of the Cellpose weight files was found.
  ``hf-mirror.com`` redirects to ``huggingface.co``. ``hf-cdn.sufy.com`` does
  not: it redirects to Hugging Face's file CDN and the body matches the
  published size. Meta's DINOv3 backbone files on dl.fbaipublicfiles.com
  return 403 and are not downloaded; the cpdino checkpoint already contains
  those weights.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

PYPI_INDEXES_ENV = "ORGANELLE_TRACE_PYPI_INDEXES"
DINOV3_URLS_ENV = "ORGANELLE_TRACE_DINOV3_URLS"

DEFAULT_PYPI_INDEXES: tuple[str, ...] = (
    "https://pypi.org/simple",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://mirrors.ustc.edu.cn/pypi/simple",
)

# Zip of facebookresearch/dinov3 main. The first URL is GitHub itself.
DEFAULT_DINOV3_ZIPS: tuple[str, ...] = (
    "https://codeload.github.com/facebookresearch/dinov3/zip/refs/heads/main",
    "https://ghfast.top/https://github.com/facebookresearch/dinov3/archive/refs/heads/main.zip",
    "https://gh-proxy.com/https://github.com/facebookresearch/dinov3/archive/refs/heads/main.zip",
)

# SHA-256 of dinov3/hub/backbones.py inside the main zip fetched from GitHub
# on 2026-12-08. Mirrors must serve this exact file. Filled in by the setup
# module once measured; the constant is assigned there after verification so
# this module does not invent a hash.
# The hash is recorded in dinov3_setup.BACKBONES_SHA256.


def _split_env(name: str) -> list[str] | None:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    return parts or None


def pypi_indexes() -> list[str]:
    """Indexes for ``pip install -i``."""

    return _split_env(PYPI_INDEXES_ENV) or list(DEFAULT_PYPI_INDEXES)


def dinov3_source_urls() -> list[str]:
    """Zip URLs for the dinov3 source tree, GitHub first."""

    return _split_env(DINOV3_URLS_ENV) or list(DEFAULT_DINOV3_ZIPS)


def index_host(index_url: str) -> str:
    return (urlparse(index_url).hostname or "").lower()
