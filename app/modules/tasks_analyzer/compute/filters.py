"""Client-side filtering. EVERY resolved filter is re-applied here, even those the server already applied.

Unknown values never match a number or boolean filter (e.g. `is_stale` on a task that was not enriched).
"""
from __future__ import annotations

from typing import Any, Callable, Sequence

from app.modules.tasks_analyzer.compute.derive import DerivedSubtask, DerivedTask
from app.modules.tasks_analyzer.models.resolved import ResolvedFilter, ResolvedWindow
from app.modules.tasks_analyzer.semantic.time_windows import Period, in_period, overlaps

ENRICHMENT_FIELDS = frozenset({"is_stale", "idle_days", "days_in_status", "completed_late"})
ENRICHMENT_ANCHORS = frozenset({"completed_date", "last_activity"})
_MISSING = object()

_TASK_VALUES: dict[str, Callable[[DerivedTask], Any]] = {
    "status": lambda d: d.fact.status,
    "status_category": lambda d: d.category,
    "priority": lambda d: d.fact.priority,
    "site": lambda d: d.fact.site_id,
    "assignee": lambda d: [a.id for a in d.fact.assignees],
    "lead": lambda d: d.fact.lead_id,
    "title": lambda d: d.fact.title,
    "assignment_type": lambda d: d.fact.assignment_type,
    "is_overdue": lambda d: d.fact.is_overdue,
    "is_due_soon": lambda d: d.is_due_soon,
    "is_late_start": lambda d: d.is_late_start,
    "is_stale": lambda d: d.is_stale,
    "is_draft": lambda d: d.fact.is_draft,
    "has_subtasks": lambda d: d.fact.subtasks_total > 0,
    "completed_late": lambda d: d.completed_late,
    "days_overdue": lambda d: d.days_overdue,
    "due_in_days": lambda d: d.due_in_days,
    "idle_days": lambda d: d.idle_days,
    "days_in_status": lambda d: d.days_in_status,
    "progress_pct": lambda d: d.progress_pct,
}

_SUBTASK_VALUES: dict[str, Callable[[DerivedSubtask], Any]] = {
    "subtask_status": lambda s: s.fact.status,
    "is_overdue": lambda s: s.is_overdue,
    "days_overdue": lambda s: s.days_overdue,
    "assignee": lambda s: [s.fact.assignee.id] if s.fact.assignee else [],
    "title": lambda s: s.fact.title,
    "site": lambda s: s.fact.site_id,
    "priority": lambda s: s.fact.parent_priority,
}


def _test(value: Any, f: ResolvedFilter) -> bool:
    op, values = f.op, f.values
    if op in ("in", "not_in"):
        hit = any(v in values for v in value) if isinstance(value, list) else value in values
        return hit if op == "in" else not hit
    if op == "contains":
        needle = (values[0] if values else "").casefold()
        return value is not None and needle in str(value).casefold()
    if op in ("is_true", "is_false"):
        return value is not None and bool(value) is (op == "is_true")
    if value is None:  # an unknown number never matches
        return False
    try:
        numbers = [float(v) for v in values]
    except ValueError:
        return False
    if op == "between":
        return len(numbers) == 2 and numbers[0] <= value <= numbers[1]
    if not numbers:
        return False
    limit = numbers[0]
    return {"gt": value > limit, "gte": value >= limit, "lt": value < limit, "lte": value <= limit,
            "eq": value == limit}.get(op, False)


def matches(d: DerivedTask, f: ResolvedFilter) -> bool:
    if f.field == "status_category" and f.op in ("in", "not_in"):  # "open" is a group of statuses
        hit = any(v == d.category or (v == "open" and d.is_open) for v in f.values)
        return hit if f.op == "in" else not hit
    if f.field == "site" and d.fact.site_id is None:
        return True  # an untagged row came from a siteIds-filtered call: the server already applied the site
    getter = _TASK_VALUES.get(f.field)
    return True if getter is None else _test(getter(d), f)  # a field that does not describe a task does not restrict


def apply_filters(items: Sequence[DerivedTask], filters: Sequence[ResolvedFilter], *,
                  skip: frozenset[str] = frozenset()) -> list[DerivedTask]:
    active = [f for f in filters if f.field not in skip]
    return [d for d in items if all(matches(d, f) for f in active)]


def _period(window: ResolvedWindow) -> Period:
    return Period(start=window.start, end=window.end, preset=window.preset,
                  label_en=window.label_en, label_ar=window.label_ar)


def apply_window(items: Sequence[DerivedTask], window: ResolvedWindow | None, *,
                 skip_enrichment_anchors: bool = False) -> list[DerivedTask]:
    """Keeps the items inside the window. With `skip_enrichment_anchors` the completed_date and last_activity windows
    are not applied yet (they need the activity log) and every item is kept."""
    if window is None or (skip_enrichment_anchors and window.on in ENRICHMENT_ANCHORS):
        return list(items)
    period = _period(window)
    if window.on == "scheduled":
        return [d for d in items if overlaps(d.fact.start_at, d.fact.due_at, period)]
    if window.on == "due_date":
        return [d for d in items if in_period(d.fact.due_at, period)]
    if window.on == "start_date":
        return [d for d in items if in_period(d.fact.start_at, period)]
    if window.on == "completed_date":
        return [d for d in items if in_period(d.fact.completed_at, period)]
    if window.on == "last_activity":
        return [d for d in items if in_period(d.fact.last_activity_at, period)]
    return list(items)


def in_subtask_window(s: DerivedSubtask, window: ResolvedWindow) -> bool:
    """A `due_date` window on a subtask query is about the SUBTASK's due date."""
    return in_period(s.fact.due_at, _period(window))


def matches_subtask(s: DerivedSubtask, f: ResolvedFilter) -> bool:
    if f.field == "site" and s.fact.site_id is None:
        return True
    getter = _SUBTASK_VALUES.get(f.field)
    return True if getter is None else _test(getter(s), f)  # parent-level fields (status_category, is_draft, …) don't apply
