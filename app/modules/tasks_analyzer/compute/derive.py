"""Per-task derived fields. Only P02's `definitions` are used: no formula is written here."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Sequence
from zoneinfo import ZoneInfo

from app.modules.tasks_analyzer.models.facts import SubtaskFact, TaskFact
from app.modules.tasks_analyzer.semantic import definitions
from app.modules.tasks_analyzer.semantic.definitions import Thresholds
from app.modules.tasks_analyzer.semantic.statuses import CATEGORY_OF, OPEN_STATUSES, SUBTASK_DONE


@dataclass(frozen=True)
class DeriveContext:
    now: datetime
    tz: ZoneInfo
    thresholds: Thresholds
    stale_after_days: int


@dataclass(frozen=True)
class DerivedTask:
    fact: TaskFact
    category: str
    is_open: bool
    days_overdue: int | None
    due_in_days: int | None
    is_due_soon: bool
    is_late_start: bool
    idle_days: int | None
    days_in_status: int | None
    is_stale: bool | None             # None = not enriched (unknown)
    stale_reason: str | None
    progress_pct: float | None
    overdue_bucket: str | None
    completed_late: bool | None       # None = completion time unknown
    due_date_local: str | None        # "YYYY-MM-DD"


@dataclass(frozen=True)
class DerivedSubtask:
    fact: SubtaskFact
    is_overdue: bool                  # due before now and not DONE
    days_overdue: int | None


def derive(fact: TaskFact, ctx: DeriveContext) -> DerivedTask:
    is_open = fact.status in OPEN_STATUSES
    days_overdue = definitions.days_overdue(fact.due_at, ctx.now, ctx.tz) if fact.is_overdue else None
    idle_days = days_in_status = None
    is_stale: bool | None = None
    stale_reason: str | None = None
    if fact.enriched:
        if fact.last_activity_at is not None:
            idle_days = definitions.day_diff(ctx.now, fact.last_activity_at, ctx.tz)
        if fact.status_since is not None:
            days_in_status = definitions.day_diff(ctx.now, fact.status_since, ctx.tz)
        is_stale, stale_reason = definitions.stale_state(is_open, idle_days, days_in_status, ctx.stale_after_days)
    completed_late = (
        fact.completed_at > fact.due_at
        if fact.status == "COMPLETED" and fact.completed_at is not None and fact.due_at is not None
        else None
    )
    return DerivedTask(
        fact=fact,
        category=CATEGORY_OF.get(fact.status, "unknown"),
        is_open=is_open,
        days_overdue=days_overdue,
        due_in_days=definitions.due_in_days(fact.due_at, ctx.now, ctx.tz),
        is_due_soon=definitions.is_due_soon(fact.status, fact.due_at, ctx.now, ctx.thresholds.due_soon_hours),
        is_late_start=definitions.is_late_start(fact.status, fact.start_at, ctx.now),
        idle_days=idle_days,
        days_in_status=days_in_status,
        is_stale=is_stale,
        stale_reason=stale_reason,
        progress_pct=definitions.progress_pct(fact.subtasks_done, fact.subtasks_total, fact.checklist_done,
                                              fact.checklist_total, fact.status),
        overdue_bucket=definitions.overdue_bucket(days_overdue),
        completed_late=completed_late,
        due_date_local=fact.due_at.astimezone(ctx.tz).date().isoformat() if fact.due_at is not None else None,
    )


def derive_all(facts: Sequence[TaskFact], ctx: DeriveContext) -> list[DerivedTask]:
    return [derive(fact, ctx) for fact in facts]


def derive_subtask(s: SubtaskFact, ctx: DeriveContext) -> DerivedSubtask:
    is_overdue = s.due_at is not None and s.due_at < ctx.now and s.status != SUBTASK_DONE
    return DerivedSubtask(
        fact=s, is_overdue=is_overdue,
        days_overdue=definitions.days_overdue(s.due_at, ctx.now, ctx.tz) if is_overdue else None,
    )
