from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

AnalysisType = Literal["status_progress", "overdue_stale"]
TaskPriority = Literal["LOW", "MEDIUM", "HIGH"]

# Canonical statuses returned by the employee task API (GET /employee/api/v1/task/by-assignee).
TaskStatus = Literal["COMPLETED", "IN_PROGRESS", "ON_HOLD"]
DONE_STATUSES: frozenset[TaskStatus] = frozenset({"COMPLETED"})
IN_PROGRESS_STATUSES: frozenset[TaskStatus] = frozenset({"IN_PROGRESS"})


class TaskAnalysisFilters(BaseModel):
    """Shared filters usable across all analysis types. Leave fields null if the user did not mention them.

    Scoped to what the employee task API actually supports (by assignee); no team/project/milestone
    filters exist there."""

    model_config = ConfigDict(extra="forbid")

    employee_name: Optional[str] = Field(
        default=None,
        description="Set only if the requester (a manager) is asking about a specific employee by name.",
    )
    priority: Optional[TaskPriority] = None
    date_from: Optional[str] = Field(default=None, description="ISO date (YYYY-MM-DD), filters on dueDate")
    date_to: Optional[str] = Field(default=None, description="ISO date (YYYY-MM-DD), filters on dueDate")


class TaskAnalysisRouterDecision(BaseModel):
    """LLM decision: which task analysis fits the user's request, plus any filters they mentioned."""

    model_config = ConfigDict(extra="forbid")

    analysis_type: AnalysisType
    confidence: float = Field(ge=0.0, le=1.0)
    needs_clarification: bool
    rationale: str
    filters: TaskAnalysisFilters


class OverdueStaleParams(BaseModel):
    """Extra params specific to the overdue/stale analysis."""

    model_config = ConfigDict(extra="forbid")

    stale_after_days: Optional[int] = Field(
        default=None,
        ge=1,
        description="Only set if the user gave a custom 'no activity' threshold; otherwise leave null.",
    )
