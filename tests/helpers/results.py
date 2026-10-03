"""Synthetic ResultSets for the answering tests (no API, no fixtures)."""
from __future__ import annotations

from typing import Any

from app.modules.tasks_analyzer.models.resolved import Caveat
from app.modules.tasks_analyzer.models.result import (
    DetailResult,
    GroupResult,
    MetricValue,
    ResultSet,
    RowResult,
    SubtaskRow,
)

AS_OF = "2026-10-03T05:00:00+00:00"


def metric(name: str, value: float | None, unit: str = "count") -> MetricValue:
    return MetricValue(name=name, value=value, unit=unit)  # type: ignore[arg-type]


def row(i: int = 1, **over: Any) -> RowResult:
    data: dict[str, Any] = dict(
        id=f"ROW-ID-{i:03d}", title=f"Task {i}", status="ON_HOLD", status_label="On hold", priority="HIGH",
        priority_label="High", due_at="2026-09-28T09:00", start_at=None, site_name="Site A", assignees=["Omar"],
        lead_name=None, days_overdue=5, due_in_days=None, idle_days=None, days_in_status=None, stale_reason=None,
        progress_pct=None, completed_at=None, completed_late=None)
    data.update(over)
    return RowResult(**data)


def subtask(i: int = 1, **over: Any) -> SubtaskRow:
    data: dict[str, Any] = dict(
        id=f"SUB-ID-{i:03d}", title=f"Sub {i}", status="PENDING", status_label="Pending", due_at="2026-10-05T09:00",
        assignee="Omar", is_overdue=False, days_overdue=None, parent_title="Task 1")
    data.update(over)
    return SubtaskRow(**data)


def result(shape: str = "metric", **over: Any) -> ResultSet:
    data: dict[str, Any] = dict(
        query_index=0, section=None, topic="status_progress", shape=shape, subject="task",
        interpretation="Open tasks", totals=[], groups=[], group_count_total=0, rows=[], subtask_rows=[],
        row_count_total=0, detail=None, yes_no=None, caveats=[], definitions_used=[], defaults_applied=[],
        data_as_of=AS_OF)
    data.update(over)
    return ResultSet(**data)


def group(label: str, count: float, *, dim: str = "status", share: float | None = None,
          overdue: float | None = None) -> GroupResult:
    metrics = [metric("task_count", count)]
    if share is not None:
        metrics.append(metric("share_pct", share, "pct"))
    if overdue is not None:
        metrics.append(metric("overdue_count", overdue))
    return GroupResult(key={dim: label.upper()}, label={dim: label}, metrics=metrics)


def detail(**over: Any) -> DetailResult:
    data: dict[str, Any] = dict(
        task=row(1, progress_pct=50.0), description=None, subtasks=[subtask(1), subtask(2, days_overdue=2)],
        subtasks_done=1, subtasks_total=2, checklist_done=3, checklist_total=4,
        last_activity_at="2026-10-01T10:00", status_since="2026-09-20T10:00", activity_count=7)
    data.update(over)
    return DetailResult(**data)


def caveat(code: str, **params: Any) -> Caveat:
    return Caveat(code=code, params=params)
