from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from time import time
from typing import Any, Dict, Optional, Tuple


@dataclass(frozen=True)
class SessionKey:
    org_id: str
    user_id: str


class InMemorySessionStore:
    """
    Minimal session storage for state_memory.

    Swap later with Redis/Postgres.
    """
    def __init__(self, ttl_seconds: int = 3600) -> None:
        self._ttl = ttl_seconds
        self._lock = RLock()
        self._data: Dict[SessionKey, Tuple[float, Dict[str, Any]]] = {}

    def get(self, key: SessionKey) -> Optional[Dict[str, Any]]:
        now = time()
        with self._lock:
            item = self._data.get(key)
            if not item:
                return None
            ts, mem = item
            if (now - ts) > self._ttl:
                self._data.pop(key, None)
                return None
            return dict(mem)

    def set(self, key: SessionKey, state_memory: Dict[str, Any]) -> None:
        with self._lock:
            self._data[key] = (time(), dict(state_memory))

    def clear(self, key: SessionKey) -> None:
        with self._lock:
            self._data.pop(key, None)
