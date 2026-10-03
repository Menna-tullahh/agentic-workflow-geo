"""Chooses the strategy (R1, R2, R3a, R3b, R5 + R6) and the API calls for each resolved query. Pure: no I/O.

First match wins, in this order: R1 detail, R2 subtasks, R3a totals, R3b grouped counts, R5 rows.
R4 (caller stats) is reserved and never selected in Phase A.
"""
from __future__ import annotations

from typing import Any

from app.integrations.taskmgmt.client import TaskFilter
from app.modules.tasks_analyzer.models.plan import ApiCall, Enrichment, ExecutionPlan, QueryPlan
from app.modules.tasks_analyzer.models.resolved import ResolvedQuery, ResolvedRequest
from app.modules.tasks_analyzer.planning.pushdown import Pushdown, completed_only, push_filters
from app.modules.tasks_analyzer.semantic.catalog import METRICS

R3A_METRICS_ALL = frozenset({"task_count", "open_count", "completion_rate", "overdue_count", "overdue_rate"})
R3A_METRICS_OPEN = frozenset({"task_count", "open_count", "overdue_count", "overdue_rate"})
R3B_METRICS = frozenset({"task_count", "share_pct", "overdue_count"})
R3B_DIMENSIONS = {"priority": "counts_priority", "site": "counts_site", "assignee": "counts_employee"}
ENRICH_FILTER_FIELDS = ("is_stale", "idle_days", "days_in_status", "completed_late")
ENRICH_WINDOWS = ("completed_date", "last_activity")
ENRICH_SORTS = ("idle_days", "days_in_status", "completed_at")


def plan(req: ResolvedRequest, *, settings: Any) -> ExecutionPlan:
    return ExecutionPlan(queries=[_plan_query(q, req, settings) for q in req.queries])


def _body(flt: TaskFilter) -> dict[str, Any]:
    return flt.to_body()


def _plan_query(q: ResolvedQuery, req: ResolvedRequest, settings: Any) -> QueryPlan:
    pd = push_filters(q, req.scope)
    notes: list[str] = []
    if completed_only(q) and pd.filter.status == "COMPLETED":
        notes.append("completed_only")
    if q.window is not None:
        notes.append("window_client_side")

    if q.shape == "detail":
        return _r1(q)
    if q.subject == "subtask":
        return _r2(q, pd, settings, notes)
    for attempt in (_r3a, _r3b):
        planned = attempt(q, pd, settings, notes)
        if planned is not None:
            return planned
    return _r5(q, pd, settings, notes)


# ---------------------------------------------------------------------- R1 / R2


def _r1(q: ResolvedQuery) -> QueryPlan:
    """The task's details already contain its activity log, subtasks and approval. The query's filters are not used."""
    if q.target_task is None:
        raise ValueError("a detail query needs a resolved target_task")
    return QueryPlan(
        query_index=q.index, strategy="R1",
        calls=[ApiCall(op="details", task_id=q.target_task.id, tag="detail")],
        site_tagging="none", pushed_fields=[], residual_fields=[], enrichment=None, notes=["details_by_id"],
    )


def _r2(q: ResolvedQuery, pd: Pushdown, settings: Any, notes: list[str]) -> QueryPlan:
    """Subtasks come from the parent tasks' details (`board/subtasks` is 401 for manager roles)."""
    if q.target_task is not None:
        fields = list(dict.fromkeys(f.field for f in q.filters))
        return QueryPlan(
            query_index=q.index, strategy="R2",
            calls=[ApiCall(op="details", task_id=q.target_task.id, tag="detail")],
            site_tagging="none", pushed_fields=[], residual_fields=fields, enrichment=None,
            notes=["subtasks_of_target", *notes],
        )
    return QueryPlan(
        query_index=q.index, strategy="R2",
        calls=[ApiCall(op="cards", filter=_body(pd.filter), tag="base")],
        site_tagging="none", pushed_fields=pd.pushed_fields, residual_fields=pd.residual_fields,
        enrichment=Enrichment(kind="details", reasons=["subtasks"], max_tasks=settings.tasks_max_enrich),
        notes=["subtasks_from_parent_details", *notes],
    )


# ---------------------------------------------------------------------- R3 (board aggregates)


def _aggregate_ok(q: ResolvedQuery, pd: Pushdown, settings: Any) -> bool:
    """What R3a and R3b share: aggregates on, task rows, no window, and nothing the board can't count for us."""
    return (
        bool(settings.tasks_use_aggregates)
        and q.subject == "task"
        and q.window is None
        and set(pd.residual_fields) <= {"is_draft"}
        and not pd.assignee_ids
        and pd.filter.search is None  # a title search is not verified on the board aggregates
    )


def _drafts_note(pd: Pushdown) -> list[str]:
    # Documented exception to D-25: board aggregates count whatever the board counts.
    return ["drafts_not_excluded"] if "is_draft" in pd.residual_fields else []


def _r3a(q: ResolvedQuery, pd: Pushdown, settings: Any, notes: list[str]) -> QueryPlan | None:
    if q.shape != "metric" or q.group_by or not _aggregate_ok(q, pd, settings):
        return None
    if any(f.field == "is_overdue" for f in q.filters):
        return None
    flt, metrics = pd.filter, set(q.metrics)
    no_status = flt.status is None and flt.excludeStatuses is None
    only_open = flt.status is None and flt.excludeStatuses == ["COMPLETED"]
    if not ((no_status and metrics <= R3A_METRICS_ALL) or (only_open and metrics <= R3A_METRICS_OPEN)):
        return None
    return QueryPlan(
        query_index=q.index, strategy="R3a",
        calls=[ApiCall(op="counts_status", filter=_body(flt), tag="base")],
        site_tagging="none", pushed_fields=pd.pushed_fields, residual_fields=pd.residual_fields, enrichment=None,
        notes=["aggregate_totals", *_drafts_note(pd), *notes],
    )


def _r3b(q: ResolvedQuery, pd: Pushdown, settings: Any, notes: list[str]) -> QueryPlan | None:
    if q.shape != "breakdown" or len(q.group_by) != 1 or q.group_by[0] not in R3B_DIMENSIONS:
        return None
    if not _aggregate_ok(q, pd, settings) or not set(q.metrics) <= R3B_METRICS:
        return None
    flt = pd.filter
    # Status constraints are limited to: none, "open only", or the OVER_DUE overlay.
    if not ((flt.status is None and flt.excludeStatuses in (None, ["COMPLETED"]))
            or (flt.status == "OVER_DUE" and flt.excludeStatuses is None)):
        return None
    dimension = q.group_by[0]
    op = R3B_DIMENSIONS[dimension]
    calls = [ApiCall(op=op, filter=_body(flt), tag="base")]  # type: ignore[arg-type]
    extra_notes: list[str] = []
    if "overdue_count" in q.metrics and flt.status != "OVER_DUE":
        # Unverified combination: OVER_DUE already excludes completed tasks, so no excludeStatuses next to it.
        overdue = {**_body(flt), "status": "OVER_DUE"}
        overdue.pop("excludeStatuses", None)
        calls.append(ApiCall(op=op, filter=overdue, tag="overdue"))  # type: ignore[arg-type]
    if "share_pct" in q.metrics and dimension == "assignee":
        calls.append(ApiCall(op="counts_status", filter=_body(flt), tag="total"))
        extra_notes.append("assignee_share_uses_distinct_total")  # a task with 2 assignees counts under both
    return QueryPlan(
        query_index=q.index, strategy="R3b", calls=calls, site_tagging="none",
        pushed_fields=pd.pushed_fields, residual_fields=pd.residual_fields, enrichment=None,
        notes=["aggregate_groups", *extra_notes, *_drafts_note(pd), *notes],
    )


# ---------------------------------------------------------------------- R5 (rows) + R6 (enrichment)


def _enrichment(q: ResolvedQuery, settings: Any) -> Enrichment | None:
    reasons: list[str] = []

    def add(name: str) -> None:
        if name not in reasons:
            reasons.append(name)

    for f in q.filters:
        if f.field in ENRICH_FILTER_FIELDS:
            add(f.field)
    for metric in q.metrics:
        spec = METRICS.get(metric)
        needs_activity = bool(spec and spec.needs_activity)
        if needs_activity or (metric == "completed_count" and q.window is not None and q.window.on == "completed_date"):
            add(metric)
    if q.window is not None and q.window.on in ENRICH_WINDOWS:
        add(q.window.on)
    if q.sort is not None and q.sort.by in ENRICH_SORTS:
        add(q.sort.by)
    if not reasons:
        return None
    return Enrichment(kind="activity", reasons=reasons, max_tasks=settings.tasks_max_enrich)


def _r5(q: ResolvedQuery, pd: Pushdown, settings: Any, notes: list[str]) -> QueryPlan:
    """Rows, then everything is computed client-side. Every status breakdown lands here (D-9)."""
    uses_assignment_type = "assignment_type" in q.group_by or any(f.field == "assignment_type" for f in q.filters)
    if uses_assignment_type:
        # Only the slow list endpoint knows the assignment type (and the site). Its filters are broken,
        # so nothing is pushed, and the scope is applied client-side too.
        fields = list(dict.fromkeys(f.field for f in q.filters))
        return QueryPlan(
            query_index=q.index, strategy="R5", calls=[ApiCall(op="task_list", filter={}, tag="base")],
            site_tagging="list_endpoint", pushed_fields=[], residual_fields=fields,
            enrichment=_enrichment(q, settings), notes=["task_list_endpoint", "scope_client_side", *notes],
        )
    base = _body(pd.filter)
    extra_notes: list[str] = []
    if len(pd.assignee_ids) >= 2:
        calls = [ApiCall(op="cards", filter={**base, "assigneeEmployeeId": employee_id}, tag=f"assignee:{employee_id}")
                 for employee_id in pd.assignee_ids]
        extra_notes.append("assignee_union")
    else:
        calls = [ApiCall(op="cards", filter=base, tag="base")]
    return QueryPlan(
        query_index=q.index, strategy="R5", calls=calls,
        site_tagging="per_site" if "site" in q.group_by else "none",
        pushed_fields=pd.pushed_fields, residual_fields=pd.residual_fields,
        enrichment=_enrichment(q, settings), notes=["rows", *extra_notes, *notes],
    )
