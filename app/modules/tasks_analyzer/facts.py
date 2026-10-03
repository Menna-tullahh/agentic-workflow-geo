from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.integrations.employee_tasks.client import TaskRecord
from app.modules.tasks_analyzer.contracts import DONE_STATUSES, IN_PROGRESS_STATUSES

_STATUS_ALIASES = {
    "completed": "COMPLETED",
    "done": "COMPLETED",
    "in progress": "IN_PROGRESS",
    "in_progress": "IN_PROGRESS",
    "on hold": "ON_HOLD",
    "on_hold": "ON_HOLD",
}


def normalize_status(raw_status: str) -> str:
    """Map a raw API status string (e.g. "In progress") to a canonical code (e.g. "IN_PROGRESS").
    Unrecognized values fall back to an uppercased/underscored version of the raw text."""
    key = (raw_status or "").strip().lower()
    if key in _STATUS_ALIASES:
        return _STATUS_ALIASES[key]
    return key.upper().replace(" ", "_") or "UNKNOWN"


def _parse_log_datetime(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def last_activity_at(task: TaskRecord) -> Optional[datetime]:
    """Most recent status-change timestamp for a task, or None if it has no logs."""
    timestamps = [ts for ts in (_parse_log_datetime(log.date_time) for log in task.logs) if ts is not None]
    return max(timestamps) if timestamps else None


def compute_status_progress_facts(tasks: List[TaskRecord]) -> Dict[str, Any]:
    by_status: Dict[str, int] = {}
    total_progress = 0

    for task in tasks:
        status = normalize_status(task.status)
        by_status[status] = by_status.get(status, 0) + 1
        total_progress += task.progress

    total = len(tasks)
    return {
        "total_tasks": total,
        "by_status": by_status,
        "avg_progress": round(total_progress / total, 1) if total else 0.0,
    }


def compute_overdue_stale_facts(
    tasks: List[TaskRecord],
    *,
    stale_after_days: int,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)

    overdue: List[Dict[str, Any]] = []
    stale: List[Dict[str, Any]] = []

    for task in tasks:
        status = normalize_status(task.status)
        if task.archived or status in DONE_STATUSES:
            continue

        if task.left_days is not None and task.left_days < 0:
            overdue.append({"id": task.id, "name": task.name, "left_days": task.left_days})

        if status in IN_PROGRESS_STATUSES:
            last_activity = last_activity_at(task)
            if last_activity is not None:
                idle_days = (now - last_activity).days
                if idle_days >= stale_after_days:
                    stale.append({"id": task.id, "name": task.name, "idle_days": idle_days})

    return {
        "overdue_count": len(overdue),
        "overdue_tasks": overdue,
        "stale_count": len(stale),
        "stale_tasks": stale,
        "stale_after_days": stale_after_days,
    }


# --- registry-facing adapters: uniform compute_facts(tasks, *, query) -> dict signature ---


def build_status_progress_facts(tasks: List[TaskRecord], *, query: Dict[str, Any]) -> Dict[str, Any]:
    return compute_status_progress_facts(tasks)


def build_overdue_stale_facts(tasks: List[TaskRecord], *, query: Dict[str, Any]) -> Dict[str, Any]:
    return compute_overdue_stale_facts(tasks, stale_after_days=query.get("stale_after_days", 14))
