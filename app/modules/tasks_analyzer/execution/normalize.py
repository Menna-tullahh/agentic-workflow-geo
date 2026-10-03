"""DTO → fact conversion. Every date goes through `dates.parse_api_datetime` (the one place that knows the formats
and the time-zone hypothesis), so facts only carry aware-UTC datetimes."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Sequence

from app.integrations.taskmgmt.dates import parse_api_datetime
from app.integrations.taskmgmt.dto import (
    Activity,
    AssigneeRef,
    TaskCard,
    TaskDetails,
    TaskListRow,
)
from app.modules.tasks_analyzer.models.facts import PersonRef, SubtaskFact, TaskDetailFact, TaskFact
from app.modules.tasks_analyzer.semantic import definitions
from app.modules.tasks_analyzer.semantic.definitions import ActivityEvent


def _people(assignees: Sequence[AssigneeRef]) -> tuple[PersonRef, ...]:
    return tuple(PersonRef(id=a.id, name=a.name or "", lead=a.lead) for a in assignees)


def _lead_id(explicit: str | None, assignees: tuple[PersonRef, ...]) -> str | None:
    """`leadEmployeeId` if the payload has it, else the first assignee flagged as lead, else None."""
    if explicit:
        return explicit
    return next((a.id for a in assignees if a.lead), None)


def fact_from_card(c: TaskCard, *, tz: str) -> TaskFact:
    """A `board/cards` row. Cards carry no site and no assignment type."""
    assignees = _people(c.assignees)
    return TaskFact(
        id=c.id, title=c.title, status=c.status, priority=c.priority, is_overdue=c.overdue, is_draft=c.draft_flag,
        start_at=parse_api_datetime(c.start_date_time, field="start", employer_tz=tz),
        due_at=parse_api_datetime(c.due_date_time, field="due", employer_tz=tz),
        assignees=assignees, lead_id=_lead_id(None, assignees),
        sub_location=c.sub_location,
        subtasks_done=c.subtask_done_count, subtasks_total=c.subtask_total_count,
        checklist_done=c.checklist_done_count, checklist_total=c.checklist_total_count,
        has_subtask_in_progress=c.has_subtask_in_progress,
    )


def fact_from_list_row(r: TaskListRow, *, tz: str) -> TaskFact:
    """A `GET /api/v1/tasks` row: the only list that knows the site and the assignment type."""
    assignees = _people(r.assignees)
    return TaskFact(
        id=r.id, title=r.title, status=r.status, priority=r.priority, is_overdue=r.overdue, is_draft=r.draft_flag,
        start_at=parse_api_datetime(r.start_date_time, field="start", employer_tz=tz),
        due_at=parse_api_datetime(r.due_date_time, field="due", employer_tz=tz),
        assignees=assignees, lead_id=_lead_id(r.lead_employee_id or (r.lead.id if r.lead else None), assignees),
        site_id=r.site.id if r.site else None, site_name=r.site.name if r.site else None,
        assignment_type=r.assignment_type,
        subtasks_done=r.subtask_done_count, subtasks_total=r.subtask_total_count,
    )


def events_from_activity(rows: Sequence[Activity], *, tz: str) -> list[ActivityEvent]:
    """Activity-log rows as events (UTC). A row whose timestamp can't be parsed is skipped."""
    events = []
    for row in rows:
        at = parse_api_datetime(row.timestamp, field="activity", employer_tz=tz)
        if at is not None:
            events.append(ActivityEvent(action_type=row.action_type, at=at, payload=row.payload))
    return events


def enrich_fact(f: TaskFact, events: Sequence[ActivityEvent], *, approved_at: datetime | None) -> TaskFact:
    """Adds what only the activity log knows. Only human actions count as activity (D-20)."""
    created = [e.at for e in events if e.action_type == "TASK_CREATED"]
    created_at = min(created) if created else None
    fallback = created_at or f.start_at
    return replace(
        f,
        enriched=True,
        created_at=created_at,
        last_activity_at=definitions.last_activity_at(events, fallback),
        status_since=definitions.status_since(events, fallback),
        completed_at=definitions.completed_at(events, approved_at) if f.status == "COMPLETED" else None,
        activity_count=sum(1 for e in events if e.action_type in definitions.COUNTED_ACTIVITY),
    )


def subtasks_from_details(d: TaskDetails, *, tz: str) -> list[SubtaskFact]:
    """The task's subtasks (drafts skipped), each carrying its parent's title, site and priority."""
    out = []
    for s in d.subtasks:
        if s.draft_flag:
            continue
        assignee = PersonRef(id=s.assignee.id, name=s.assignee.name or "", lead=s.assignee.lead) if s.assignee else None
        out.append(SubtaskFact(
            id=s.id, parent_id=d.id, parent_title=d.title, title=s.title, status=s.status,
            due_at=parse_api_datetime(s.due_date_time, field="subtask_due", employer_tz=tz), assignee=assignee,
            site_id=d.site.id if d.site else None, site_name=d.site.name if d.site else None,
            parent_priority=d.priority,
        ))
    return out


def _checklist_counts(d: TaskDetails) -> tuple[int, int]:
    total = done = 0
    if d.requirements is not None:
        total = len(d.requirements.pre_start_checklist) + len(d.requirements.completion_checklist)
    if d.execution is not None:
        states = [*d.execution.pre_start_checklist_state.values(), *d.execution.completion_checklist_state.values()]
        done = sum(1 for state in states if state.checked)
    return done, total


def detail_from_details(d: TaskDetails, *, tz: str) -> TaskDetailFact:
    """A task's full details as one enriched fact plus its subtasks and events."""
    assignees = _people(d.assignees)
    done, total = _checklist_counts(d)
    base = TaskFact(
        id=d.id, title=d.title, status=d.status, priority=d.priority, is_overdue=d.overdue, is_draft=d.draft_flag,
        start_at=parse_api_datetime(d.start_date_time, field="start", employer_tz=tz),
        due_at=parse_api_datetime(d.due_date_time, field="due", employer_tz=tz),
        assignees=assignees, lead_id=_lead_id(d.lead_employee_id or (d.lead.id if d.lead else None), assignees),
        site_id=d.site.id if d.site else None, site_name=d.site.name if d.site else None,
        sub_location=d.sub_location, assignment_type=d.assignment_type,
        subtasks_done=d.subtask_done_count, subtasks_total=d.subtask_total_count,
        checklist_done=done, checklist_total=total,
        has_subtask_in_progress=any(s.status == "IN_PROGRESS" for s in d.subtasks),
    )
    events = events_from_activity(d.activity_log, tz=tz)
    approved_at = parse_api_datetime(d.approval.approved_at if d.approval else None, field="approved_at", employer_tz=tz)
    return TaskDetailFact(
        task=enrich_fact(base, events, approved_at=approved_at),
        subtasks=tuple(subtasks_from_details(d, tz=tz)), events=tuple(events),
        approved_at=approved_at, description=d.description,
    )


def with_site(f: TaskFact, site_id: str, site_name: str) -> TaskFact:
    return replace(f, site_id=site_id, site_name=site_name)
