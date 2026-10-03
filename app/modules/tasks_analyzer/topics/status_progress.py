"""Topic pack: status and progress questions."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class SectionSpec:
    section: str
    shape: Literal["metric", "breakdown", "list"]
    metrics: tuple[str, ...]
    filters: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    group_by: tuple[str, ...] = ()
    time_window: dict | None = None
    sort: tuple[str, str] | None = None
    limit: int | None = None


SUMMARY_PRESET: tuple[SectionSpec, ...] = (
    SectionSpec("status", "breakdown", ("task_count", "share_pct", "overdue_count"), group_by=("status",)),
    SectionSpec("headline", "metric", ("task_count", "open_count", "completion_rate", "overdue_count")),
    SectionSpec("today", "list", (), filters=(("status_category", "in", ("open",)),),
                time_window={"on": "scheduled", "preset": "today"}, sort=("due_at", "asc"), limit=5),
    SectionSpec("in_review", "metric", ("task_count",), filters=(("status_category", "in", ("in_review",)),)),
)

DEFAULT_BREAKDOWN_DIMENSION: str = "status"

ANSWER_GUIDANCE_EN: str = "Lead with the total and the main status split or the completion rate."
