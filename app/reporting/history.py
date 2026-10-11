"""The conversation's analytics history: a bounded list of answered questions kept in the state memory.

Any analytics module can append to it; the export node reads it. Only successful analytics answers are stored."""
from __future__ import annotations

import logging
import uuid
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ValidationError

from app.reporting.blocks import ReportBlock

logger = logging.getLogger(__name__)

HISTORY_KEY = "analytics_history"


class HistoryEntry(BaseModel):
    id: str
    module: str
    asked_at: str                         # ISO UTC
    language: Literal["en", "ar"]
    question: str
    answer_text: str
    blocks: list[ReportBlock] = []
    data_as_of: str | None = None


def new_entry_id() -> str:
    return uuid.uuid4().hex[:12]


def _raw_entries(state_memory: Mapping[str, Any] | None) -> list:
    history = (state_memory or {}).get(HISTORY_KEY)
    entries = history.get("entries") if isinstance(history, Mapping) else None
    return list(entries) if isinstance(entries, list) else []


def append_entry(state_memory: Mapping[str, Any] | None, entry: HistoryEntry, *, limit: int) -> dict[str, Any]:
    """A new memory dict with `entry` appended and only the last `limit` entries kept; other keys are untouched.
    limit <= 0 turns the history off (the memory comes back unchanged)."""
    memory = dict(state_memory or {})
    if limit <= 0:
        return memory
    entries = [*_raw_entries(memory), entry.model_dump(mode="json")][-limit:]
    memory[HISTORY_KEY] = {"entries": entries, "updated_at": entry.asked_at}
    return memory


def load_entries(state_memory: Mapping[str, Any] | None) -> list[HistoryEntry]:
    """The stored entries, oldest first. An entry that no longer validates is skipped (logged), never fatal."""
    out: list[HistoryEntry] = []
    for raw in _raw_entries(state_memory):
        try:
            out.append(HistoryEntry.model_validate(raw))
        except ValidationError:
            logger.warning("analytics_history: skipped an entry that does not validate")
    return out
