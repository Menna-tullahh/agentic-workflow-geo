"""Typed shapes of the Task Management API payloads. Unknown fields are ignored; raw dates stay raw (`Any`).

P06 parses the dates with `dates.parse_api_datetime`.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, alias_generator=to_camel)


class AssigneeRef(ApiModel):
    id: str
    name: str | None = None
    lead: bool = False


class SiteRef(ApiModel):
    id: str
    name: str | None = None


class ActorRef(ApiModel):
    id: str | None = None
    name: str | None = None
    role: str | None = None


class TaskCard(ApiModel):  # POST board/cards row
    id: str
    title: str = ""
    priority: str | None = None
    status: str
    overdue: bool = False
    draft_flag: bool = False
    assignees: list[AssigneeRef] = []
    sub_location: str | None = None
    start_date_time: Any = None
    due_date_time: Any = None
    subtask_done_count: int = 0
    subtask_total_count: int = 0
    has_subtask_in_progress: bool = False
    checklist_done_count: int = 0
    checklist_total_count: int = 0


class TaskListRow(ApiModel):  # GET /api/v1/tasks row (inside the Spring Page)
    id: str
    title: str = ""
    priority: str | None = None
    status: str
    overdue: bool = False
    draft_flag: bool = False
    site: SiteRef | None = None
    assignment_type: str | None = None
    assignees: list[AssigneeRef] = []
    lead: AssigneeRef | None = None
    lead_employee_id: str | None = None
    start_date_time: Any = None
    due_date_time: Any = None
    subtask_done_count: int = 0
    subtask_total_count: int = 0


class ChecklistItem(ApiModel):
    id: str
    text: str = ""
    order: int = 0


class ChecklistState(ApiModel):
    item_id: str | None = None
    checked: bool = False
    checked_at: Any = None


class Subtask(ApiModel):
    id: str
    title: str = ""
    status: str
    due_date_time: Any = None
    assignee: AssigneeRef | None = None
    draft_flag: bool = False
    checklist: list[ChecklistItem] = []
    checklist_state: list[ChecklistState] = []


class Requirements(ApiModel):
    pre_start_checklist: list[ChecklistItem] = []
    completion_checklist: list[ChecklistItem] = []


class Execution(ApiModel):
    pre_start_checklist_state: dict[str, ChecklistState] = {}
    completion_checklist_state: dict[str, ChecklistState] = {}


class Approval(ApiModel):
    approved_by_employee_id: str | None = None
    approved_by_name: str | None = None
    approved_at: Any = None


class Activity(ApiModel):  # activity-log row and details.activityLog row
    id: str | None = None
    task_id: str | None = None
    subtask_id: str | None = None
    action_type: str
    actor: ActorRef | None = None
    timestamp: Any = None
    payload: dict[str, Any] = {}


class TaskDetails(ApiModel):
    id: str
    title: str = ""
    description: str | None = None
    priority: str | None = None
    status: str
    overdue: bool = False
    draft_flag: bool = False
    site: SiteRef | None = None
    sub_location: str | None = None
    start_date_time: Any = None
    due_date_time: Any = None
    assignment_type: str | None = None
    assignees: list[AssigneeRef] = []
    lead: AssigneeRef | None = None
    lead_employee_id: str | None = None
    requirements: Requirements | None = None
    execution: Execution | None = None
    subtasks: list[Subtask] = []
    activity_log: list[Activity] = []
    approval: Approval | None = None
    subtask_done_count: int = 0
    subtask_total_count: int = 0


class SiteEmployee(ApiModel):
    id: str
    name: str = ""
    work_style: str | None = None


class Enums(ApiModel):
    task_status: list[str] = []
    subtask_status: list[str] = []
    task_priority: list[str] = []
    assignment_type: list[str] = []
