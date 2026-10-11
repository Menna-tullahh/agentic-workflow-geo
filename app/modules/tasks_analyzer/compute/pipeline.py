"""plan → executor → compute, one query at a time (the executor's cache is shared by all of them)."""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Sequence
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
from app.modules.tasks_analyzer.tracing import summarize_result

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


def run_all(req: ResolvedRequest, plan: ExecutionPlan, executor: Executor, *, settings: Any, clock: Clock,
            trace: list[dict] | None = None) -> list[ResultSet]:
    """`trace` (debug only): one dict per query is appended to it (facts fetched, rows left after each filter,
    timings). It never changes the results."""
    plans = {qp.query_index: qp for qp in plan.queries}
    results: list[ResultSet] = []
    for q in req.queries:
        rec: dict | None = None
        if trace is not None:
            rec = {"query_index": q.index, "strategy": plans[q.index].strategy}
            trace.append(rec)   # appended first, so a query that fails still leaves its trace
        results.append(_run_query(q, plans[q.index], req, executor, settings, clock, rec))
    return results


def _funnel(derived: Sequence[DerivedTask], filters: Sequence, window) -> list[dict]:
    """How many rows are left after each filter and the window (every filter is an independent AND)."""
    steps: list[dict] = [{"step": "fetched", "rows": len(derived)}]
    current = list(derived)
    for f in filters:
        current = apply_filters(current, [f])
        steps.append({"step": "filter", "field": f.field, "op": f.op, "values": list(f.values),
                      "origin": f.origin, "rows": len(current)})
    if window is not None:
        current = apply_window(current, window)
        steps.append({"step": "window", "on": window.on, "preset": window.preset,
                      "start": window.start.isoformat(), "end": window.end.isoformat(), "rows": len(current)})
    return steps


def _ms(since: float) -> int:
    return int((time.perf_counter() - since) * 1000)


def _run_query(q: ResolvedQuery, qp: QueryPlan, req: ResolvedRequest, executor: Executor, settings: Any,
               clock: Clock, rec: dict | None = None) -> ResultSet:
    ctx = DeriveContext(
        now=req.now, tz=_zone(req.timezone),
        thresholds=Thresholds(stale_after_days=q.stale_after_days,
                              due_soon_hours=int(getattr(settings, "tasks_due_soon_hours", DEFAULT_DUE_SOON_HOURS))),
        stale_after_days=q.stale_after_days,
    )
    lang, scope, as_of = req.language, req.scope, clock.now()
    started = time.perf_counter()
    fetched = executor.fetch(qp)
    if rec is not None:
        rec["timings_ms"] = {"fetch": _ms(started), "enrich": 0}
    computing = time.perf_counter()
    try:
        if qp.strategy in ("R3a", "R3b"):
            if rec is not None:
                rec["counts"] = {tag: summarize_result(counts) for tag, counts in fetched.counts.items()}
            return build_result_from_counts(q, fetched, lang=lang, scope=scope, as_of=as_of)
        if qp.strategy == "R1":
            if rec is not None and fetched.detail is not None:
                rec["detail"] = {"subtasks": len(fetched.detail.subtasks), "events": len(fetched.detail.events)}
            return build_detail_result(q, fetched, ctx, lang, scope=scope, as_of=as_of)
        if q.subject == "subtask":
            return _run_subtasks(q, qp, fetched, ctx, executor, lang, scope, as_of, rec)
        return _run_rows(q, qp, fetched, ctx, executor, lang, scope, as_of, rec)
    finally:
        if rec is not None:
            timings = rec["timings_ms"]
            timings["compute"] = max(0, _ms(computing) - timings["enrich"])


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
              scope, as_of, rec: dict | None = None) -> ResultSet:
    derived = derive_all(fr.facts, ctx)
    if rec is not None:
        rec["facts"] = {"fetched": len(fr.facts), "by_status": dict(Counter(f.status for f in fr.facts))}
    # Everything that doesn't need the activity log first: it decides which tasks are worth looking up.
    pre = apply_window(apply_filters(derived, q.filters, skip=ENRICHMENT_FIELDS), q.window, skip_enrichment_anchors=True)
    if qp.enrichment is not None:
        ids = _candidates(pre)
        enriching = time.perf_counter()
        fr = executor.enrich(fr, ids, qp.enrichment.kind)
        if rec is not None:
            rec["timings_ms"]["enrich"] = _ms(enriching)
            rec["enrichment"] = {"kind": qp.enrichment.kind, "reasons": list(qp.enrichment.reasons),
                                 "candidates": len(ids), "enriched_facts": sum(1 for f in fr.facts if f.enriched)}
        derived = derive_all(fr.facts, ctx)
        candidates = apply_window(apply_filters(derived, q.filters, skip=ENRICHMENT_FIELDS), q.window,
                                  skip_enrichment_anchors=True)
        fr = _with_caveats(fr, _unknown_caveats(q, qp, candidates))
    items = apply_window(apply_filters(derived, q.filters), q.window)  # every filter, every window
    if rec is not None:
        rec["funnel"] = _funnel(derived, q.filters, q.window)
    return build_result(q, items, fetch=fr, ctx=ctx, lang=lang, scope=scope, as_of=as_of)


def _run_subtasks(q: ResolvedQuery, qp: QueryPlan, fr: FetchResult, ctx: DeriveContext, executor: Executor, lang: str,
                  scope, as_of, rec: dict | None = None) -> ResultSet:
    window = q.window
    subtask_window = window if window is not None and window.on == "due_date" else None  # the subtask's own due date
    parent_window = None if subtask_window is not None else window
    if qp.enrichment is not None:  # no named task: look at the subtasks of the matching parent tasks
        parent_filters = [f for f in q.filters if f.field not in SUBTASK_LEVEL_FIELDS]
        derived = derive_all(fr.facts, ctx)
        pre = apply_window(apply_filters(derived, parent_filters, skip=ENRICHMENT_FIELDS), parent_window,
                           skip_enrichment_anchors=True)
        ids = _candidates(pre, with_subtasks=True)
        enriching = time.perf_counter()
        fr = executor.enrich(fr, ids, qp.enrichment.kind)
        if rec is not None:
            rec["timings_ms"]["enrich"] = _ms(enriching)
            rec["enrichment"] = {"kind": qp.enrichment.kind, "reasons": list(qp.enrichment.reasons),
                                 "candidates": len(ids), "enriched_facts": sum(1 for f in fr.facts if f.enriched)}
        derived = derive_all(fr.facts, ctx)
        parents = apply_window(apply_filters(derived, parent_filters), parent_window)
        kept = {d.fact.id for d in parents}
        subtasks = [s for s in fr.subtasks if s.parent_id in kept]
        parent_step = {"step": "parent tasks matching the parent-level filters and window", "rows": len(parents)}
    else:  # a named task: its own subtasks
        subtasks = list(fr.subtasks)
        parent_step = None
    derived_subtasks = [derive_subtask(s, ctx) for s in subtasks]
    chosen = [s for s in derived_subtasks
              if all(matches_subtask(s, f) for f in q.filters)
              and (subtask_window is None or in_subtask_window(s, subtask_window))]
    if rec is not None:
        steps = [{"step": "subtasks fetched", "rows": len(fr.subtasks)}]
        if parent_step is not None:
            steps.append(parent_step)
        steps += [{"step": "subtasks of the chosen parents", "rows": len(derived_subtasks)},
                  {"step": "subtask filters and window", "rows": len(chosen)}]
        rec["funnel"] = steps
    return build_subtask_result(q, chosen, fetch=fr, ctx=ctx, lang=lang, scope=scope, as_of=as_of)
