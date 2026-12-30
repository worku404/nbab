"""Gemini cooldown-aware key pool."""

from __future__ import annotations

import random
import time
from typing import Any, Callable

from worker.providers.gemini.errors import (
    GeminiConfigError,
    MAX_QUOTA_COOLDOWN_SECONDS,
)
from worker.providers.key_pool import CooldownKeyPool

DEFAULT_QUOTA_COOLDOWN_SECONDS = 60
TRANSIENT_COOLDOWN_SECONDS = 20
UNSUPPORTED_MODEL_COOLDOWN_SECONDS = 86_400
INVALID_KEY_COOLDOWN_SECONDS = 3_600


class GeminiKeyPool(CooldownKeyPool):
    """Thread-safe key pool managing per-(key, model) and global key cooldowns."""

    def __init__(
        self,
        keys: tuple[str, ...],
        labels: tuple[str, ...] = (),
        clock_fn: Callable[[], float] = time.monotonic,
        shuffle_fn: Callable[[list[Any]], None] = random.shuffle,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        super().__init__(
            keys=keys,
            labels=labels,
            clock_fn=clock_fn,
            shuffle_fn=shuffle_fn,
            jitter_fn=jitter_fn,
            config_error_cls=GeminiConfigError,
            provider_label="Gemini",
            quota_cooldown_seconds=DEFAULT_QUOTA_COOLDOWN_SECONDS,
            max_quota_cooldown_seconds=MAX_QUOTA_COOLDOWN_SECONDS,
            transient_cooldown_seconds=TRANSIENT_COOLDOWN_SECONDS,
            unsupported_model_cooldown_seconds=UNSUPPORTED_MODEL_COOLDOWN_SECONDS,
            invalid_key_cooldown_seconds=INVALID_KEY_COOLDOWN_SECONDS,
        )
