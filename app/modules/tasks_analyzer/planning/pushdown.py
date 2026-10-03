"""Which filters the server can apply for us (pushdown) and which must be applied client-side (residual).

Pure: this module only imports the `TaskFilter` model (the shape of the server filter), never the client.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.integrations.taskmgmt.client import TaskFilter
from app.modules.tasks_analyzer.models.resolved import ResolvedQuery, Scope
from app.modules.tasks_analyzer.semantic.statuses import (
    OPEN_STATUSES,
    STORED_STATUSES,
    statuses_for_category,
)

COMPLETION_METRICS = frozenset({"completed_count", "completed_late_count", "on_time_rate"})


@dataclass(frozen=True)
class Pushdown:
    filter: TaskFilter
    assignee_ids: list[str]           # > 1 → one cards call per assignee (union)
    pushed_fields: list[str]
    residual_fields: list[str]


def is_completion_question(q: ResolvedQuery) -> bool:
    """Asks about completion time: a completion metric, or a window on the completion date."""
    return bool(COMPLETION_METRICS.intersection(q.metrics)) or (q.window is not None and q.window.on == "completed_date")


def completed_only(q: ResolvedQuery) -> bool:
    """Rule 10 applies: a completion question with no status constraint of its own (and not an overdue one)."""
    if q.subject == "subtask" or not is_completion_question(q):
        return False
    has_status = any(f.field in ("status", "status_category") for f in q.filters)
    overdue = any(f.field == "is_overdue" and f.op == "is_true" for f in q.filters)
    return not has_status and not overdue


def push_filters(q: ResolvedQuery, scope: Scope) -> Pushdown:
    """Applies the pushdown table (P05 spec, rules 1–11) in order. For a subtask query only rules 1, 2, 3 and 8
    apply (scope, site, priority): the other filters describe the subtasks themselves, so they cannot be pushed to
    the parent-task call. That includes `title`, which is the SUBTASK's title there (decision 2026-10-03)."""
    filters = q.filters
    subtask = q.subject == "subtask"
    body: dict[str, Any] = {}
    pushed: set[int] = set()           # indices of the filters the server applies completely
    assignee_ids: list[str] = []

    # Rules 1 + 3: sites. The site filter intersects the supervisor's scope.
    site_idx = [i for i, f in enumerate(filters) if f.field == "site" and f.op == "in"]
    sites: list[str] | None = None
    for i in site_idx:
        sites = list(filters[i].values) if sites is None else [s for s in sites if s in filters[i].values]
        pushed.add(i)
    if sites is not None and not sites:  # two disjoint site filters: defensive, keep the first
        sites = list(filters[site_idx[0]].values)
        pushed -= set(site_idx[1:])
    if scope.kind == "sites" and scope.site_ids is not None:
        if sites is None:
            sites = list(scope.site_ids)
        else:
            inside = [s for s in sites if s in scope.site_ids]
            if inside:
                sites = inside
            else:  # cannot happen (P04 returns a limitation); never go outside the scope
                sites = list(scope.site_ids)
                pushed -= set(site_idx)
    if sites is not None:
        body["siteIds"] = sites

    # Rule 2: an employee's own tasks.
    if scope.kind == "own" and scope.assignee_id:
        body["assigneeEmployeeId"] = scope.assignee_id

    # Rules 4, 5, 6: assignee (task queries only; a subtask's assignee is not the task's assignees).
    if not subtask:
        for i, f in enumerate(filters):
            if f.field != "assignee" or f.op != "in":
                continue
            if scope.kind == "own":
                if f.values == [scope.assignee_id]:
                    pushed.add(i)
            elif len(f.values) == 1 and "assigneeEmployeeId" not in body:
                body["assigneeEmployeeId"] = f.values[0]
                pushed.add(i)
            elif len(f.values) >= 2 and not assignee_ids and "assigneeEmployeeId" not in body:
                # Served by one call per id (union by task id). Not "pushed": there is no single server filter,
                # which also keeps the aggregate strategies (R3) out, because they cannot union.
                assignee_ids = list(f.values)

    # Rule 7: status constraints (task queries only).
    status_idx = [i for i, f in enumerate(filters) if f.field in ("status", "status_category")]
    if not subtask:
        overdue_idx = [i for i, f in enumerate(filters) if f.field == "is_overdue" and f.op == "is_true"]
        if overdue_idx:
            # OVER_DUE is an overlay and the only status the server can be asked for here: the status
            # filters stay residual.
            body["status"] = "OVER_DUE"
            pushed.update(overdue_idx)
        else:
            remaining = set(STORED_STATUSES)
            for i in status_idx:
                f = filters[i]
                members = set(f.values) if f.field == "status" else set().union(
                    *(statuses_for_category(category) for category in f.values))
                remaining = remaining & members if f.op == "in" else remaining - members
            if len(remaining) == 1:
                body["status"] = next(iter(remaining))
            elif remaining == set(OPEN_STATUSES):
                body["excludeStatuses"] = ["COMPLETED"]
            elif remaining != set(STORED_STATUSES):
                body["excludeStatuses"] = sorted(set(STORED_STATUSES) - remaining)
            pushed.update(status_idx)

    # Rule 8: one priority.
    for i, f in enumerate(filters):
        if f.field == "priority" and f.op == "in" and len(f.values) == 1 and "priority" not in body:
            body["priority"] = f.values[0]
            pushed.add(i)

    # Rule 9: title search (task queries only: a subtask query's title is the subtask's, not the parent's).
    for i, f in enumerate(filters):
        if (not subtask and f.field == "title" and f.op == "contains" and len(f.values) == 1
                and "search" not in body):
            body["search"] = f.values[0]
            pushed.add(i)

    # Rule 10: a completion-time question only concerns completed tasks.
    if completed_only(q) and "status" not in body and "excludeStatuses" not in body:
        body["status"] = "COMPLETED"

    # Rule 11 (everything else) is simply "not pushed". A field counts as pushed only if all its filters were.
    fields = list(dict.fromkeys(f.field for f in filters))
    pushed_fields = [name for name in fields
                     if all(i in pushed for i, f in enumerate(filters) if f.field == name)]
    residual_fields = [name for name in fields if name not in pushed_fields]
    return Pushdown(filter=TaskFilter(**body), assignee_ids=assignee_ids,
                    pushed_fields=pushed_fields, residual_fields=residual_fields)
