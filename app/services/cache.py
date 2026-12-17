"""Simple thread-safe TTL cache for analytical queries and aggregated Parquet summaries."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple


class TTLCache:
    """In-memory key-value cache with per-entry expiration."""

    def __init__(self, ttl_seconds: int = 300, max_entries: int = 256) -> None:
        self._ttl = max(1, ttl_seconds)
        self._max_entries = max(16, max_entries)
        self._lock = threading.RLock()
        self._store: Dict[str, Tuple[float, Any]] = {}

    def get(self, key: str) -> Optional[Any]:
        now = time.monotonic()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            expires_at, value = item
            if now >= expires_at:
                self._store.pop(key, None)
                return None
            return value

    def set(self, key: str, value: Any, ttl_seconds: Optional[int] = None) -> Any:
        ttl = self._ttl if ttl_seconds is None else max(1, ttl_seconds)
        expires_at = time.monotonic() + ttl
        with self._lock:
            if len(self._store) >= self._max_entries:
                # Evict oldest expiring key
                oldest_key = min(self._store, key=lambda k: self._store[k][0])
                self._store.pop(oldest_key, None)
            self._store[key] = (expires_at, value)
        return value

    def get_or_compute(
        self, key: str, fn: Callable[[], Any], ttl_seconds: Optional[int] = None
    ) -> Any:
        cached = self.get(key)
        if cached is not None:
            return cached
        value = fn()
        return self.set(key, value, ttl_seconds=ttl_seconds)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "entries": len(self._store),
                "max_entries": self._max_entries,
                "ttl_seconds": self._ttl,
            }
