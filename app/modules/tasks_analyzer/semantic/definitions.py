"""Exact formulas for every derived value (overdue, stale, progress, …). Pure functions: `now` and `tz` are
always parameters, nothing reads the system clock (PLAN §4)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from .statuses import is_open


@dataclass(frozen=True)
class Thresholds:
    stale_after_days: int = 14                       # settings.tasks_stale_default_days
    due_soon_hours: int = 48                         # settings.tasks_due_soon_hours


OVERDUE_BUCKETS: tuple[tuple[int, int | None, str], ...] = ((0, 1, "0-1d"), (2, 3, "2-3d"), (4, 7, "4-7d"), (8, None, ">7d"))

# D-20: human actions only
COUNTED_ACTIVITY: frozenset[str] = frozenset({
    "STATUS_CHANGED", "TASK_UPDATED", "LEAD_CHANGED", "ASSIGNEE_CHANGED", "SUBTASK_ADDED",
    "SUBTASK_STATUS_CHANGED", "CHECKLIST_ITEM_CHECKED", "PHOTO_UPLOADED", "PHOTO_DELETED",
    "DOCUMENT_UPLOADED", "CHECKPOINT_CONFIRMED", "NOTE_TO_EMPLOYEE", "INTERNAL_NOTE", "COMMENT_ADDED",
    "APPROVED", "REJECTED", "COMPLETED_BY_OVERRIDE", "CLIENT_PROOF_APPROVED", "CLIENT_PROOF_REJECTED"})
COMPLETION_ACTIONS: frozenset[str] = frozenset({"APPROVED", "COMPLETED_BY_OVERRIDE"})


@dataclass(frozen=True)
class ActivityEvent:           # what P06 gives P07 (already parsed to UTC)
    action_type: str
    at: datetime
    payload: Mapping[str, Any]


def day_diff(later: datetime, earlier: datetime, tz: ZoneInfo) -> int:
    """Calendar-day difference in the user's TZ: (later_local.date() - earlier_local.date()).days."""
    return (later.astimezone(tz).date() - earlier.astimezone(tz).date()).days


def days_overdue(due_at: datetime | None, now: datetime, tz: ZoneInfo) -> int | None:
    """max(0, day_diff(now, due_at)); None if due_at is None."""
    if due_at is None:
        return None
    return max(0, day_diff(now, due_at, tz))


def due_in_days(due_at: datetime | None, now: datetime, tz: ZoneInfo) -> int | None:
    """day_diff(due_at, now); negative if past; None if due_at is None."""
    if due_at is None:
        return None
    return day_diff(due_at, now, tz)


def is_due_soon(status: str, due_at: datetime | None, now: datetime, hours: int) -> bool:
    """Open and now <= due_at <= now + hours."""
    if due_at is None or not is_open(status):
        return False
    return now <= due_at <= now + timedelta(hours=hours)


def is_late_start(status: str, start_at: datetime | None, now: datetime) -> bool:
    """status == NOT_STARTED and start_at < now."""
    return status == "NOT_STARTED" and start_at is not None and start_at < now


def progress_pct(subtasks_done: int, subtasks_total: int, checklist_done: int, checklist_total: int,
                 status: str) -> float | None:
    """D-18: subtasks if total>0; else checklist if total>0; else 100.0 if COMPLETED; else None.
    Rounded to 1 decimal."""
    if subtasks_total > 0:
        return round(subtasks_done / subtasks_total * 100, 1)
    if checklist_total > 0:
        return round(checklist_done / checklist_total * 100, 1)
    if status == "COMPLETED":
        return 100.0
    return None


def last_activity_at(events: Sequence[ActivityEvent], fallback: datetime | None) -> datetime | None:
    """Max `at` over events whose action_type is in COUNTED_ACTIVITY; else `fallback`
    (the TASK_CREATED time if present, else start_at)."""
    counted = [e.at for e in events if e.action_type in COUNTED_ACTIVITY]
    return max(counted) if counted else fallback


def status_since(events: Sequence[ActivityEvent], fallback: datetime | None) -> datetime | None:
    """`at` of the LAST STATUS_CHANGED event; else `fallback` (TASK_CREATED time, else start_at)."""
    changes = [e.at for e in events if e.action_type == "STATUS_CHANGED"]
    return max(changes) if changes else fallback


def completed_at(events: Sequence[ActivityEvent], approved_at: datetime | None) -> datetime | None:
    """Latest event in COMPLETION_ACTIONS, or a STATUS_CHANGED with payload.to == 'COMPLETED'; else approved_at."""
    done = [
        e.at for e in events
        if e.action_type in COMPLETION_ACTIONS
        or (e.action_type == "STATUS_CHANGED" and e.payload.get("to") == "COMPLETED")
    ]
    return max(done) if done else approved_at


def stale_state(is_open: bool, idle_days: int | None, days_in_status: int | None,
                threshold: int) -> tuple[bool, str | None]:
    """D-7: (False, None) if not open. Reasons: 'no_activity' (idle ≥ threshold), 'stuck_in_status'
    (days_in_status ≥ threshold), 'both'. Unknown values (None) never count as stale."""
    if not is_open:
        return False, None
    idle = idle_days is not None and idle_days >= threshold
    stuck = days_in_status is not None and days_in_status >= threshold
    if idle and stuck:
        return True, "both"
    if idle:
        return True, "no_activity"
    if stuck:
        return True, "stuck_in_status"
    return False, None


def overdue_bucket(days: int | None) -> str | None:
    """'0-1d' / '2-3d' / '4-7d' / '>7d'; None for None or a negative number."""
    if days is None:
        return None
    for low, high, name in OVERDUE_BUCKETS:
        if days >= low and (high is None or days <= high):
            return name
    return None
