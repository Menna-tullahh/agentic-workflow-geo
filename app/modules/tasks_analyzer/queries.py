from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.modules.tasks_analyzer.contracts import OverdueStaleParams, TaskAnalysisFilters

DEFAULT_STALE_AFTER_DAYS = 14


def _client_filters(filters: TaskAnalysisFilters) -> Dict[str, Any]:
    """Filters applied client-side after fetching. The employee task API
    (GET /employee/api/v1/task/by-assignee) only accepts employeeId server-side."""
    out: Dict[str, Any] = {}
    if filters.priority:
        out["priority"] = filters.priority
    if filters.date_from:
        out["date_from"] = filters.date_from
    if filters.date_to:
        out["date_to"] = filters.date_to
    return out


def build_status_progress_query(
    *,
    employee_ids: List[str],
    filters: TaskAnalysisFilters,
    params: None = None,
    settings: Any = None,
) -> Dict[str, Any]:
    return {
        "employee_ids": employee_ids,
        "group_by": "status",
        **_client_filters(filters),
    }


def build_overdue_stale_query(
    *,
    employee_ids: List[str],
    filters: TaskAnalysisFilters,
    params: Optional[OverdueStaleParams],
    settings: Any = None,
) -> Dict[str, Any]:
    stale_after_days = (
        (params.stale_after_days if params else None)
        or getattr(settings, "tasks_stale_default_days", None)
        or DEFAULT_STALE_AFTER_DAYS
    )
    return {
        "employee_ids": employee_ids,
        "overdue": True,
        "stale": True,
        "stale_after_days": stale_after_days,
        **_client_filters(filters),
    }
