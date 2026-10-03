"""Facts: the API's tasks and subtasks in one frozen, normalized shape (aware-UTC datetimes), so no later part
ever sees a raw API payload."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping

from app.integrations.taskmgmt.client import CountsResult
from app.modules.tasks_analyzer.models.resolved import Caveat
from app.modules.tasks_analyzer.semantic.definitions import ActivityEvent


@dataclass(frozen=True)
class PersonRef:
    id: str
    name: str
    lead: bool = False


@dataclass(frozen=True)
class TaskFact:
    id: str
    title: str
    status: str
    priority: str | None
    is_overdue: bool                     # API flag (D-6)
    is_draft: bool
    start_at: datetime | None            # aware UTC
    due_at: datetime | None              # aware UTC
    assignees: tuple[PersonRef, ...]
    lead_id: str | None
    site_id: str | None = None           # None unless tagged / from list or details
    site_name: str | None = None
    sub_location: str | None = None
    assignment_type: str | None = None
    subtasks_done: int = 0
    subtasks_total: int = 0
    checklist_done: int = 0
    checklist_total: int = 0
    has_subtask_in_progress: bool = False
    # enrichment (None until enriched)
    enriched: bool = False
    created_at: datetime | None = None
    last_activity_at: datetime | None = None
    status_since: datetime | None = None
    completed_at: datetime | None = None
    activity_count: int | None = None    # counted (D-20) events


@dataclass(frozen=True)
class SubtaskFact:
    id: str
    parent_id: str
    parent_title: str
    title: str
    status: str
    due_at: datetime | None
    assignee: PersonRef | None
    site_id: str | None = None
    site_name: str | None = None
    parent_priority: str | None = None


@dataclass(frozen=True)
class TaskDetailFact:
    task: TaskFact                       # enriched=True (the activity log is part of the details)
    subtasks: tuple[SubtaskFact, ...]
    events: tuple[ActivityEvent, ...]
    approved_at: datetime | None
    description: str | None


@dataclass(frozen=True)
class FetchResult:
    query_index: int
    facts: tuple[TaskFact, ...]          # unique by id (union of per-assignee / per-site calls)
    subtasks: tuple[SubtaskFact, ...] = ()
    counts: Mapping[str, CountsResult] = field(default_factory=dict)   # by ApiCall.tag (R3)
    detail: TaskDetailFact | None = None  # R1 / R2 with target
    caveats: tuple[Caveat, ...] = ()
    base_total: int | None = None        # totalElements of the base cards call (exact count for its server filter)
