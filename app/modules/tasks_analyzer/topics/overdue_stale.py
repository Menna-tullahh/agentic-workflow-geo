"""Topic pack: overdue, late, due-soon, late-start and stale questions."""
from __future__ import annotations

from .status_progress import SectionSpec

SUMMARY_PRESET: tuple[SectionSpec, ...] = (
    SectionSpec("headline", "metric",
                ("overdue_count", "overdue_rate", "avg_days_overdue", "max_days_overdue")),
    SectionSpec("by_priority", "breakdown", ("task_count",),
                filters=(("is_overdue", "is_true", ()),), group_by=("priority",)),
    SectionSpec("oldest", "list", (), filters=(("is_overdue", "is_true", ()),),
                sort=("days_overdue", "desc"), limit=5),
    SectionSpec("due_soon", "metric", ("due_soon_count",)),
    SectionSpec("stale", "metric", ("stale_count",)),
)

DEFAULT_BREAKDOWN_DIMENSION: str = "priority"

ANSWER_GUIDANCE_EN: str = (
    "Lead with how many tasks are overdue or stale. Name the worst ones (most days overdue / idle) first. "
    "When stale, say whether it's due to no activity or being stuck in a status."
)
