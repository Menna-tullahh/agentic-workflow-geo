"""Computed results: exact numbers and display-ready rows (no raw API shapes, no ids in text)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.modules.tasks_analyzer.models.resolved import Caveat


class MetricValue(BaseModel):
    name: str
    value: float | None
    unit: Literal["count", "pct", "days"]


class GroupResult(BaseModel):
    key: dict[str, str]               # dimension → code/id (e.g. {"status": "ON_HOLD"})
    label: dict[str, str]             # dimension → display label in the request language
    metrics: list[MetricValue]


class RowResult(BaseModel):           # display-ready, no raw DTO
    id: str                           # kept for structured results (D-22); never put in response_text (D-21)
    title: str
    status: str
    status_label: str
    priority: str | None
    priority_label: str | None
    due_at: str | None                # local ISO "YYYY-MM-DDTHH:MM" in the request TZ
    start_at: str | None
    site_name: str | None
    assignees: list[str]
    lead_name: str | None
    days_overdue: int | None
    due_in_days: int | None
    idle_days: int | None
    days_in_status: int | None
    stale_reason: str | None
    progress_pct: float | None
    completed_at: str | None
    completed_late: bool | None


class SubtaskRow(BaseModel):
    id: str
    title: str
    status: str
    status_label: str
    due_at: str | None
    assignee: str | None
    is_overdue: bool
    days_overdue: int | None
    parent_title: str


class DetailResult(BaseModel):
    task: RowResult
    description: str | None
    subtasks: list[SubtaskRow]
    subtasks_done: int
    subtasks_total: int
    checklist_done: int
    checklist_total: int
    last_activity_at: str | None
    status_since: str | None
    activity_count: int | None


class ResultSet(BaseModel):
    query_index: int
    section: str | None
    topic: str
    shape: Literal["metric", "breakdown", "list", "detail"]
    subject: Literal["task", "subtask"]
    interpretation: str               # describe.py, request language
    totals: list[MetricValue]
    groups: list[GroupResult]         # after sort + limit
    group_count_total: int
    rows: list[RowResult]             # list shape, after sort + limit
    subtask_rows: list[SubtaskRow]    # subtask list shape
    row_count_total: int              # matching rows before limit
    detail: DetailResult | None
    yes_no: bool | None               # only when the query asked yes/no
    caveats: list[Caveat]
    definitions_used: list[str]
    defaults_applied: list[str]
    data_as_of: str                   # ISO UTC of clock.now()
