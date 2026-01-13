from __future__ import annotations

import copy
import json
import threading
from hashlib import sha256
from typing import Dict, Optional

from app.core.time import utc_now_iso
from app.memory.store import StateStore
from app.memory.types import MemoryEnvelope, StateMemory


class InMemoryStateStore(StateStore):
    """Simple thread-safe in-memory state store.

    Intended for local development and initial integration.
    Replace with a DB-backed store for production.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data: Dict[str, MemoryEnvelope] = {}

    def get(self, thread_id: str) -> Optional[MemoryEnvelope]:
        with self._lock:
            env = self._data.get(thread_id)
            if env is None:
                return None
            # Return a defensive copy so callers cannot mutate store state.
            return MemoryEnvelope(
                thread_id=env.thread_id,
                version=env.version,
                data=copy.deepcopy(env.data),
                updated_at_iso=env.updated_at_iso,
                etag=env.etag,
            )

    def put(self, thread_id: str, data: StateMemory) -> MemoryEnvelope:
        with self._lock:
            prev = self._data.get(thread_id)
            version = (prev.version + 1) if prev else 1
            updated_at = utc_now_iso()
            # Stable hash across runs/processes.
            payload = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
            etag = sha256(payload.encode("utf-8")).hexdigest()
            env = MemoryEnvelope(
                thread_id=thread_id,
                version=version,
                data=copy.deepcopy(data),
                updated_at_iso=updated_at,
                etag=etag,
            )
            self._data[thread_id] = env
            return MemoryEnvelope(
                thread_id=env.thread_id,
                version=env.version,
                data=copy.deepcopy(env.data),
                updated_at_iso=env.updated_at_iso,
                etag=env.etag,
            )

    def delete(self, thread_id: str) -> None:
        with self._lock:
            self._data.pop(thread_id, None)
