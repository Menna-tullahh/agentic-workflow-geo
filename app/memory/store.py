from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from app.memory.types import MemoryEnvelope, StateMemory


class StateStore(ABC):
    """Storage-agnostic interface for state memory.

    Backends can implement in-memory, PostgreSQL, Redis, etc.
    """

    @abstractmethod
    def get(self, thread_id: str) -> Optional[MemoryEnvelope]:
        ...

    @abstractmethod
    def put(self, thread_id: str, data: StateMemory) -> MemoryEnvelope:
        ...

    @abstractmethod
    def delete(self, thread_id: str) -> None:
        ...
