"""plan → executor → compute, one query at a time (the executor's cache is shared by all of them)."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.modules.tasks_analyzer.clock import Clock
from app.modules.tasks_analyzer.compute.aggregate import (
    build_detail_result,
    build_result,
    build_result_from_counts,
    build_subtask_result,
)
from app.modules.tasks_analyzer.compute.derive import DeriveContext, DerivedTask, derive_all, derive_subtask
from app.modules.tasks_analyzer.compute.filters import (
    ENRICHMENT_FIELDS,
    apply_filters,
    apply_window,
    in_subtask_window,
    matches_subtask,
)
from app.modules.tasks_analyzer.execution.executor import Executor
from app.modules.tasks_analyzer.models.facts import FetchResult
from app.modules.tasks_analyzer.models.plan import ExecutionPlan, QueryPlan
from app.modules.tasks_analyzer.models.resolved import Caveat, ResolvedQuery, ResolvedRequest
from app.modules.tasks_analyzer.models.result import ResultSet
from app.modules.tasks_analyzer.semantic.definitions import Thresholds

DEFAULT_TIMEZONE = "Africa/Cairo"
DEFAULT_DUE_SOON_HOURS = 48
# Filters that describe the subtask itself; every other filter of a subtask query describes its parent task.
SUBTASK_LEVEL_FIELDS = frozenset({"subtask_status", "is_overdue", "days_overdue", "assignee", "title"})
_STALE_REASONS = frozenset({"is_stale", "idle_days", "days_in_status", "stale_count", "avg_idle_days", "max_idle_days",
                            "avg_days_in_status"})
_COMPLETION_REASONS = frozenset({"completed_count", "completed_late", "completed_late_count", "on_time_rate",
                                 "completed_date"})
_FAR = datetime.max.replace(tzinfo=timezone.utc)


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:  # unknown or empty zone name: fall back to the default
        return ZoneInfo(DEFAULT_TIMEZONE)


def run_all(req: ResolvedRequest, plan: ExecutionPlan, executor: Executor, *, settings: Any, clock: Clock) -> list[ResultSet]:
    plans = {qp.query_index: qp for qp in plan.queries}
    return [_run_query(q, plans[q.index], req, executor, settings, clock) for q in req.queries]


def _run_query(q: ResolvedQuery, qp: QueryPlan, req: ResolvedRequest, executor: Executor, settings: Any,
               clock: Clock) -> ResultSet:
    ctx = DeriveContext(
        now=req.now, tz=_zone(req.timezone),
        thresholds=Thresholds(stale_after_days=q.stale_after_days,
                              due_soon_hours=int(getattr(settings, "tasks_due_soon_hours", DEFAULT_DUE_SOON_HOURS))),
        stale_after_days=q.stale_after_days,
    )
    lang, scope, as_of = req.language, req.scope, clock.now()
    fetched = executor.fetch(qp)
    if qp.strategy in ("R3a", "R3b"):
        return build_result_from_counts(q, fetched, lang=lang, scope=scope, as_of=as_of)
    if qp.strategy == "R1":
        return build_detail_result(q, fetched, ctx, lang, scope=scope, as_of=as_of)
    if q.subject == "subtask":
        return _run_subtasks(q, qp, fetched, ctx, executor, lang, scope, as_of)
    return _run_rows(q, qp, fetched, ctx, executor, lang, scope, as_of)


def _candidates(items: list[DerivedTask], *, with_subtasks: bool = False) -> list[str]:
    """Ids to look up, earliest due date first (no due date last)."""
    chosen = [d for d in items if not with_subtasks or d.fact.subtasks_total > 0]
    chosen.sort(key=lambda d: d.fact.due_at or _FAR)  # stable: equal dates keep the server order
    return [d.fact.id for d in chosen]


def _with_caveats(fr: FetchResult, extra: list[Caveat]) -> FetchResult:
    return replace(fr, caveats=(*fr.caveats, *extra)) if extra else fr


def _unknown_caveats(q: ResolvedQuery, qp: QueryPlan, candidates: list[DerivedTask]) -> list[Caveat]:
    """What enrichment could not settle: candidates whose activity is still unknown (cap, failure or time budget).
    They are counted BEFORE the enrichment-field filters and the completion window drop them."""
    if qp.enrichment is None:
        return []
    reasons = set(qp.enrichment.reasons)
    caveats: list[Caveat] = []
    if reasons & _STALE_REASONS:
        count = sum(1 for d in candidates if d.is_stale is None and d.is_open)
        if count:
            caveats.append(Caveat(code="stale_unknown", params={"count": count}))
    if reasons & _COMPLETION_REASONS:
        count = sum(1 for d in candidates if d.fact.status == "COMPLETED" and d.fact.completed_at is None)
        if count:
            caveats.append(Caveat(code="completion_time_unknown", params={"count": count}))
    return caveats


def _run_rows(q: ResolvedQuery, qp: QueryPlan, fr: FetchResult, ctx: DeriveContext, executor: Executor, lang: str,
              scope, as_of) -> ResultSet:
    derived = derive_all(fr.facts, ctx)
    # Everything that doesn't need the activity log first: it decides which tasks are worth looking up.
    pre = apply_window(apply_filters(derived, q.filters, skip=ENRICHMENT_FIELDS), q.window, skip_enrichment_anchors=True)
    if qp.enrichment is not None:
        fr = executor.enrich(fr, _candidates(pre), qp.enrichment.kind)
        derived = derive_all(fr.facts, ctx)
        candidates = apply_window(apply_filters(derived, q.filters, skip=ENRICHMENT_FIELDS), q.window,
                                  skip_enrichment_anchors=True)
        fr = _with_caveats(fr, _unknown_caveats(q, qp, candidates))
    items = apply_window(apply_filters(derived, q.filters), q.window)  # every filter, every window
    return build_result(q, items, fetch=fr, ctx=ctx, lang=lang, scope=scope, as_of=as_of)


def _run_subtasks(q: ResolvedQuery, qp: QueryPlan, fr: FetchResult, ctx: DeriveContext, executor: Executor, lang: str,
                  scope, as_of) -> ResultSet:
    window = q.window
    subtask_window = window if window is not None and window.on == "due_date" else None  # the subtask's own due date
    parent_window = None if subtask_window is not None else window
    if qp.enrichment is not None:  # no named task: look at the subtasks of the matching parent tasks
        parent_filters = [f for f in q.filters if f.field not in SUBTASK_LEVEL_FIELDS]
        derived = derive_all(fr.facts, ctx)
        pre = apply_window(apply_filters(derived, parent_filters, skip=ENRICHMENT_FIELDS), parent_window,
                           skip_enrichment_anchors=True)
        fr = executor.enrich(fr, _candidates(pre, with_subtasks=True), qp.enrichment.kind)
        derived = derive_all(fr.facts, ctx)
        parents = apply_window(apply_filters(derived, parent_filters), parent_window)
        kept = {d.fact.id for d in parents}
        subtasks = [s for s in fr.subtasks if s.parent_id in kept]
    else:  # a named task: its own subtasks
        subtasks = list(fr.subtasks)
    derived_subtasks = [derive_subtask(s, ctx) for s in subtasks]
    chosen = [s for s in derived_subtasks
              if all(matches_subtask(s, f) for f in q.filters)
              and (subtask_window is None or in_subtask_window(s, subtask_window))]
    return build_subtask_result(q, chosen, fetch=fr, ctx=ctx, lang=lang, scope=scope, as_of=as_of)
