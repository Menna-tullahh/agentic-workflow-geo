"""Request models: what the LLM fills (strict-mode safe), what the canonicalizer produces, and the outcomes."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.modules.tasks_analyzer.semantic.roles import RoleScope

# --------------------------------------------------------------------------- LLM-facing schema
# Rules: extra="forbid", NO defaults (optional = nullable), NO numeric constraints (bounds live in validator.py).
# The Literal lists are written out on purpose; a test asserts they equal the P02 catalog keys.

StatusValue = Literal["NOT_STARTED", "IN_PROGRESS", "ON_HOLD", "AWAITING_CLIENT_RESPONSE",
                      "DONE_PENDING", "PENDING_VERIFICATION", "PENDING_APPROVAL", "COMPLETED"]
FieldName = Literal["status", "status_category", "priority", "site", "assignee", "lead", "title",
                    "assignment_type", "is_overdue", "is_due_soon", "is_late_start", "is_stale", "is_draft",
                    "has_subtasks", "completed_late", "days_overdue", "due_in_days", "idle_days",
                    "days_in_status", "progress_pct", "subtask_status"]
MetricName = Literal["task_count", "share_pct", "open_count", "completion_rate", "overdue_count", "overdue_rate",
                     "avg_days_overdue", "max_days_overdue", "avg_progress_pct", "subtask_completion_rate",
                     "due_soon_count", "late_start_count", "stale_count", "avg_idle_days", "max_idle_days",
                     "avg_days_in_status", "completed_count", "completed_late_count", "on_time_rate"]
DimensionName = Literal["status", "status_category", "priority", "site", "assignee", "assignment_type",
                        "overdue_bucket", "due_date", "subtask_status", "parent_task"]
OpName = Literal["in", "not_in", "eq", "gt", "gte", "lt", "lte", "between", "contains", "is_true", "is_false"]
AnchorName = Literal["scheduled", "due_date", "start_date", "completed_date", "last_activity"]
PresetName = Literal["today", "yesterday", "tomorrow", "this_week", "last_week", "next_week", "this_month",
                     "last_month", "next_month", "last_n_days", "next_n_days", "before_today", "custom"]
TopicName = Literal["status_progress", "overdue_stale"]
ShapeName = Literal["metric", "breakdown", "list", "detail", "summary"]
OosReason = Literal["not_tasks", "write_action", "trend_history", "other"]


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: FieldName
    op: OpName
    values: list[str]              # strings only; "@me" allowed for assignee/lead; [] for is_true/is_false


class TimeWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: AnchorName
    preset: PresetName
    n_days: int | None
    from_date: str | None          # dates as YYYY-MM-DD
    to_date: str | None


class Sort(BaseModel):
    model_config = ConfigDict(extra="forbid")
    by: str                        # a metric name (metric/breakdown) or a LIST_SORT_FIELDS entry (list)
    direction: Literal["asc", "desc"]


class AnalyticsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: TopicName
    shape: ShapeName
    subject: Literal["task", "subtask"]
    metrics: list[MetricName]
    filters: list[Filter]
    time_window: TimeWindow | None
    group_by: list[DimensionName]
    sort: Sort | None
    limit: int | None
    target_task: str | None
    stale_after_days: int | None
    yes_no: bool


class AnalyticsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    queries: list[AnalyticsQuery]
    is_follow_up: bool
    needs_clarification: bool
    clarification_question: str | None
    out_of_scope: bool
    out_of_scope_reason: OosReason | None
    confidence: float


# --------------------------------------------------------------------------- internal models (not sent to the LLM)


class ValidationIssue(BaseModel):
    code: str
    path: str
    message: str
    repairable: bool = True


class CanonicalFilter(BaseModel):
    field: str
    op: str
    values: list[str]
    origin: Literal["llm", "default"]          # "default" = added by the canonicalizer


class CanonicalQuery(BaseModel):
    index: int
    topic: str
    shape: Literal["metric", "breakdown", "list", "detail"]   # summary is already expanded
    subject: Literal["task", "subtask"]
    metrics: list[str]
    filters: list[CanonicalFilter]
    time_window: TimeWindow | None
    group_by: list[str]
    sort: Sort | None
    limit: int | None
    target_task: str | None
    stale_after_days: int | None
    yes_no: bool
    section: str | None                        # set when produced by a summary preset (e.g. "headline")
    defaults_applied: list[str]


class CanonicalRequest(BaseModel):
    language: Literal["en", "ar"]
    source_text: str
    is_follow_up: bool                         # always False in Phase A
    summary_topic: str | None                  # topic of the summary preset, if the request was a summary
    confidence: float
    queries: list[CanonicalQuery]              # ≥ 1


class UnderstandOutcome(BaseModel):
    kind: Literal["analytics", "clarification", "out_of_scope", "unavailable"]
    language: Literal["en", "ar"]
    request: CanonicalRequest | None           # only for kind == "analytics"
    message_key: str | None                    # i18n key for the non-analytics kinds
    message_text: str | None                   # the LLM's clarification_question (already in the user's language)
    out_of_scope_reason: str | None
    issues: list[ValidationIssue]              # last validation issues (for audit)
    llm_calls: int


@dataclass(frozen=True)
class UnderstandContext:
    now: datetime                              # aware UTC (Clock)
    timezone: str                              # IANA, from the request context (default Africa/Cairo)
    locale: str
    role_scope: RoleScope                      # P02 roles.scope_for(context.role)
    week_start: str                            # settings.tasks_week_start


@dataclass(frozen=True)
class UnderstandResult:
    outcome: UnderstandOutcome
    events: list[tuple[str, dict, str]]        # (event_type, payload, severity) for audit_event(...)
    attempts: list[dict] = field(default_factory=list)   # per LLM call: purpose, user prompt, parsed request (debug)
    system_prompt: str = ""                   # the system prompt used (debug shows its size and hash)
