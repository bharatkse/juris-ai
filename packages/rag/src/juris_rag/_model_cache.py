"""
Load a Hugging Face model from the local cache first.

sentence-transformers contacts the Hub on every load, even for a model
already in the local cache. On 2026-12-08 the API container restarted
before DNS was up: the startup warm-up failed ("Temporary failure in name
resolution") although both models were cached, and the first chat turn
loaded them itself. A cached model now loads with no network; only a
model missing from the cache is downloaded.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


def load_cached_first(load: Callable[..., T], *, model_name: str) -> T:
    """``load(local_files_only=True)``; on a cache miss (OSError), ``load()``."""

    try:
        return load(local_files_only=True)
    except OSError:
        logger.info(
            "Model not in the local cache; loading it from the Hub.",
            extra={"model": model_name},
        )
        return load()


__all__ = ["load_cached_first"]
