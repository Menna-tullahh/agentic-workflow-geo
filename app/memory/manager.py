from __future__ import annotations

from typing import Any, Dict, Optional

from app.core.time import utc_now_iso
from app.memory.merge import deep_merge
from app.memory.store import StateStore
from app.memory.types import StateMemory, ThreadKey


class StateMemoryManager:
    """High-level helper to load/update/persist state memory for a request."""

    def __init__(self, store: StateStore) -> None:
        self._store = store

    def build_thread_id(
        self,
        *,
        employer_id: str,
        user_id: str,
        channel: str,
        conversation_id: str,
    ) -> str:
        return ThreadKey(
            employer_id=employer_id,
            user_id=user_id,
            channel=channel,
            conversation_id=conversation_id,
        ).to_thread_id()

    def load(self, thread_id: str) -> StateMemory:
        env = self._store.get(thread_id)
        return dict(env.data) if env else {}

    def persist(self, thread_id: str, memory: StateMemory) -> None:
        # Add minimal bookkeeping, but keep schema flexible.
        mem = dict(memory or {})
        mem.setdefault("_meta", {})
        mem["_meta"] = deep_merge(
            mem.get("_meta") or {},
            {"updated_at": utc_now_iso()},
        )
        self._store.put(thread_id, mem)

    def merge(self, memory: StateMemory, patch: Dict[str, Any]) -> StateMemory:
        return deep_merge(memory or {}, patch)

    def get_path(self, memory: StateMemory, path: str, default: Any = None) -> Any:
        cur: Any = memory
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def set_path(self, memory: StateMemory, path: str, value: Any) -> StateMemory:
        parts = path.split(".")
        out = dict(memory or {})
        cur: Dict[str, Any] = out
        for p in parts[:-1]:
            nxt = cur.get(p)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[p] = nxt
            cur = nxt
        cur[parts[-1]] = value
        return out


def is_affirmative(text: str) -> bool:
    t = (text or "").strip().lower()
    return t in {"yes", "y", "yeah", "yep", "confirm", "confirmed", "ok", "okay", "sure", "proceed", "go ahead"}


def is_negative(text: str) -> bool:
    t = (text or "").strip().lower()
    return t in {"no", "n", "nope", "cancel", "stop", "don't", "do not"}
