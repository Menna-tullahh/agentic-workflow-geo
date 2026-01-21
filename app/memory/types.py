from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


StateMemory = Dict[str, Any]


@dataclass(frozen=True)
class ThreadKey:
    """A stable identifier for a conversation thread.

    The specific shape can evolve, but the key must remain stable for a given
    user/session/channel combination.
    """

    employer_id: str
    user_id: str
    channel: str
    conversation_id: str

    def to_thread_id(self) -> str:
        return f"{self.employer_id}:{self.user_id}:{self.channel}:{self.conversation_id}"


@dataclass
class MemoryEnvelope:
    """Stored state memory blob with minimal metadata."""

    thread_id: str
    version: int
    data: StateMemory
    updated_at_iso: str

    etag: Optional[str] = None
