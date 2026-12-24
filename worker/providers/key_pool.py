"""Shared thread-safe API key pool strategies for LLM providers."""

from __future__ import annotations

import hashlib
import logging
import math
import random
import threading
import time
from typing import Any, Callable, Optional, Sequence

from worker.providers.json_utils import safe_log_text


DEFAULT_QUOTA_COOLDOWN_SECONDS = 60
MAX_QUOTA_COOLDOWN_SECONDS = 86_400
TRANSIENT_COOLDOWN_SECONDS = 20
UNSUPPORTED_MODEL_COOLDOWN_SECONDS = 86_400
INVALID_KEY_COOLDOWN_SECONDS = 3_600

logger = logging.getLogger(__name__)


def key_fingerprint(api_key: str) -> str:
    """Return a short non-reversible identifier for logs and cooldown keys."""
    return hashlib.sha256((api_key or "").encode("utf-8")).hexdigest()[:12]


class RoundRobinKeyPool:
    """Thread-safe round-robin key pool that quarantines rejected credentials."""

    def __init__(
        self,
        keys: tuple[str, ...],
        names: tuple[str, ...] = (),
        *,
        exhausted_error_cls: type[Exception] = RuntimeError,
        exhausted_message: str = "All configured API keys were rejected.",
    ) -> None:
        self._keys = list(keys)
        self._names = {
            key: (names[index] if index < len(names) else f"key_{index + 1}")
            for index, key in enumerate(keys)
        }
        self._exhausted_error_cls = exhausted_error_cls
        self._exhausted_message = exhausted_message
        self._dead: set[str] = set()
        self._index = 0
        self._lock = threading.Lock()

    def next_key(self) -> str:
        with self._lock:
            alive = [key for key in self._keys if key not in self._dead]
            if not alive:
                raise self._exhausted_error_cls(self._exhausted_message)
            key = alive[self._index % len(alive)]
            self._index += 1
            return key

    def label_for(self, key: str) -> str:
        return self._names.get(key, "unknown_key_slot")

    def mark_dead(self, key: str) -> None:
        with self._lock:
            self._dead.add(key)

    @property
    def size(self) -> int:
        with self._lock:
            return sum(key not in self._dead for key in self._keys)


class CooldownKeyPool:
    """Thread-safe key pool managing per-(key, model) and global key cooldowns."""

    def __init__(
        self,
        keys: tuple[str, ...],
        labels: tuple[str, ...] = (),
        clock_fn: Callable[[], float] = time.monotonic,
        shuffle_fn: Callable[[list[Any]], None] = random.shuffle,
        jitter_fn: Callable[[float, float], float] = random.uniform,
        *,
        config_error_cls: type[Exception] = ValueError,
        provider_label: str = "Provider",
        quota_cooldown_seconds: int = DEFAULT_QUOTA_COOLDOWN_SECONDS,
        max_quota_cooldown_seconds: int = MAX_QUOTA_COOLDOWN_SECONDS,
        transient_cooldown_seconds: int = TRANSIENT_COOLDOWN_SECONDS,
        unsupported_model_cooldown_seconds: int = UNSUPPORTED_MODEL_COOLDOWN_SECONDS,
        invalid_key_cooldown_seconds: int = INVALID_KEY_COOLDOWN_SECONDS,
    ) -> None:
        if not keys:
            raise config_error_cls(f"{type(self).__name__} requires at least one API key.")
        self._keys = list(keys)
        self._labels = {
            key: (labels[index] if index < len(labels) else f"key_{index + 1}")
            for index, key in enumerate(keys)
        }
        self._fingerprints = {key: key_fingerprint(key) for key in keys}
        self._clock = clock_fn
        self._shuffle = shuffle_fn
        self._jitter = jitter_fn
        self._provider_label = provider_label
        self._quota_cooldown_seconds = quota_cooldown_seconds
        self._max_quota_cooldown_seconds = max_quota_cooldown_seconds
        self._transient_cooldown_seconds = transient_cooldown_seconds
        self._unsupported_model_cooldown_seconds = unsupported_model_cooldown_seconds
        self._invalid_key_cooldown_seconds = invalid_key_cooldown_seconds
        self._global_disabled: dict[str, dict[str, Any]] = {}
        self._cooldowns: dict[tuple[str, str], dict[str, Any]] = {}
        self._quota_failure_counts: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def partition_keys(
        self, model_name: str
    ) -> tuple[list[tuple[int, str, str]], list[dict[str, Any]]]:
        """Split configured keys into shuffled healthy candidates and active cooldowns."""
        with self._lock:
            now = self._clock()
            healthy: list[tuple[int, str, str]] = []
            cooled_down: list[dict[str, Any]] = []

            for idx, api_key in enumerate(self._keys, start=1):
                fp = self._fingerprints[api_key]
                global_entry = self._global_disabled.get(fp)
                if global_entry is not None:
                    if global_entry["until"] <= now:
                        del self._global_disabled[fp]
                    else:
                        cooled_down.append({
                            "key_index": idx,
                            "status": global_entry["status"],
                            "message": global_entry["reason"],
                            "retry_after_seconds": max(1, int(round(global_entry["until"] - now))),
                        })
                        continue

                cooldown = self._cooldowns.get((fp, model_name))
                if cooldown is not None:
                    if cooldown["until"] <= now:
                        del self._cooldowns[(fp, model_name)]
                    else:
                        cooled_down.append({
                            "key_index": idx,
                            "status": cooldown["status"],
                            "message": cooldown["reason"],
                            "retry_after_seconds": max(1, int(round(cooldown["until"] - now))),
                        })
                        continue

                healthy.append((idx, api_key, fp))

            self._shuffle(healthy)
            return healthy, cooled_down

    def record_failure(
        self,
        *,
        key_index: int,
        api_key: str,
        fingerprint: str,
        model_name: str,
        status_code: Optional[int],
        message: Optional[str],
        retry_after: Optional[int],
        elapsed_ms: int,
    ) -> dict[str, Any]:
        """Record key failure cooldown using exponential 429 backoff and status-specific TTLs."""
        slot = self._labels.get(api_key, f"key_{key_index}")
        logger.warning(
            "%s request failed: model=%s key_index=%s key_slot=%s fp=%s status=%s elapsed_ms=%s reason=%s",
            self._provider_label,
            model_name,
            key_index,
            slot,
            fingerprint,
            status_code or "network",
            elapsed_ms,
            safe_log_text(message or "", 200),
        )

        with self._lock:
            now = self._clock()
            if status_code == 429:
                quota_key = (fingerprint, model_name)
                failure_count = self._quota_failure_counts.get(quota_key, 0) + 1
                self._quota_failure_counts[quota_key] = failure_count

                backoff = self._quota_cooldown_seconds
                for _ in range(failure_count - 1):
                    if backoff >= self._max_quota_cooldown_seconds:
                        break
                    backoff = min(backoff * 2, self._max_quota_cooldown_seconds)

                provider_retry_after = retry_after or self._quota_cooldown_seconds
                base_ttl = max(backoff, provider_retry_after)
                jitter_max = min(30.0, base_ttl * 0.1)
                jitter = (
                    min(jitter_max, max(0.0, self._jitter(0.0, jitter_max)))
                    if jitter_max
                    else 0.0
                )
                ttl = min(
                    self._max_quota_cooldown_seconds,
                    math.ceil(base_ttl + jitter),
                )
                self._cooldowns[quota_key] = {
                    "until": now + ttl,
                    "status": 429,
                    "reason": message or "Quota exceeded",
                }
                return {
                    "key_index": key_index,
                    "status": 429,
                    "message": message,
                    "retry_after_seconds": ttl,
                }

            if status_code in (401, 403):
                self._global_disabled[fingerprint] = {
                    "until": now + self._invalid_key_cooldown_seconds,
                    "status": status_code,
                    "reason": message or "Key rejected",
                }
                return {"key_index": key_index, "status": status_code, "message": message}

            if status_code == 404:
                self._cooldowns[(fingerprint, model_name)] = {
                    "until": now + self._unsupported_model_cooldown_seconds,
                    "status": 404,
                    "reason": message or "Model unavailable",
                }
                return {"key_index": key_index, "status": 404, "message": message}

            if status_code in (500, 502, 503, 504) or status_code is None:
                self._cooldowns[(fingerprint, model_name)] = {
                    "until": now + self._transient_cooldown_seconds,
                    "status": status_code or 503,
                    "reason": message or "Transient upstream failure",
                }
                return {
                    "key_index": key_index,
                    "status": status_code,
                    "message": message,
                    "retry_after_seconds": self._transient_cooldown_seconds,
                }

            return {"key_index": key_index, "status": status_code, "message": message}

    def record_success(self, *, fingerprint: str, model_name: str) -> None:
        """Reset repeated-quota backoff after this key succeeds for this model."""
        with self._lock:
            self._quota_failure_counts.pop((fingerprint, model_name), None)

    def label_for(self, key: str) -> str:
        """Return the environment variable name, never the credential itself."""
        with self._lock:
            return self._labels.get(key, "unknown_key_slot")

    def seconds_until_next_available(self, models: Sequence[str]) -> Optional[float]:
        """Return seconds until at least one key becomes usable on any of `models`, or None if all globally disabled."""
        with self._lock:
            now = self._clock()
            shortest_wait: Optional[float] = None
            for api_key in self._keys:
                fp = self._fingerprints[api_key]
                global_entry = self._global_disabled.get(fp)
                global_wait = 0.0
                if global_entry is not None:
                    if global_entry["until"] <= now:
                        del self._global_disabled[fp]
                    else:
                        global_wait = global_entry["until"] - now

                for model_name in models:
                    cooldown = self._cooldowns.get((fp, model_name))
                    model_wait = 0.0
                    if cooldown is not None:
                        if cooldown["until"] <= now:
                            del self._cooldowns[(fp, model_name)]
                        else:
                            model_wait = cooldown["until"] - now

                    wait = max(global_wait, model_wait)
                    if wait <= 0.0:
                        return 0.0
                    if shortest_wait is None or wait < shortest_wait:
                        shortest_wait = wait
            return shortest_wait
