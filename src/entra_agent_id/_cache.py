"""TTL-based in-memory token cache.

Caches ``AccessToken`` instances keyed by an arbitrary string.
Thread-safe via ``threading.Lock``.
"""

from __future__ import annotations

import threading
import time
from typing import NamedTuple


class AccessToken(NamedTuple):
    """Mirrors ``azure.core.credentials.AccessToken``."""

    token: str
    expires_on: int


# Tokens are considered expired this many seconds before their actual expiry
# to avoid using a token that is about to expire during a network round-trip.
_EXPIRY_BUFFER_SECONDS = 5 * 60  # 5 minutes


class TokenCache:
    """Simple TTL cache for access tokens."""

    def __init__(self) -> None:
        self._store: dict[str, AccessToken] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> AccessToken | None:
        """Return a cached token if it exists and is still valid."""
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            if entry.expires_on - _EXPIRY_BUFFER_SECONDS <= time.time():
                del self._store[key]
                return None
            return entry

    def put(self, key: str, token: AccessToken) -> None:
        """Store a token in the cache."""
        with self._lock:
            self._store[key] = token

    def clear(self) -> None:
        """Remove all cached tokens."""
        with self._lock:
            self._store.clear()
