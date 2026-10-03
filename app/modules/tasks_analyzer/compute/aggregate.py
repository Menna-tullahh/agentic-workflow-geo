"""Metrics, grouping, sorting and the ResultSet builders.

Four builders: `build_result` (task rows), `build_subtask_result` (subtask rows), `build_result_from_counts`
(R3: the board's own counts) and `build_detail_result` (R1). The optional `scope` and `as_of` arguments fill the
interpretation sentence and `data_as_of`; without them those fields are empty.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Sequence
from zoneinfo import ZoneInfo

from app.integrations.taskmgmt.client import CountsResult
from app.modules.tasks_analyzer.compute import describe
from app.modules.tasks_analyzer.compute.derive import (
    DeriveContext,
    DerivedSubtask,
    DerivedTask,
    derive,
    derive_subtask,
)
from app.modules.tasks_analyzer.models.facts import FetchResult
from app.modules.tasks_analyzer.models.resolved import Caveat, ResolvedQuery, Scope
from app.modules.tasks_analyzer.models.result import (
    DetailResult,
    GroupResult,
    MetricValue,
    ResultSet,
    RowResult,
    SubtaskRow,
)
from app.modules.tasks_analyzer.semantic.catalog import LIST_SORT_FIELDS, METRICS, label
from app.modules.tasks_analyzer.semantic.definitions import OVERDUE_BUCKETS
from app.modules.tasks_analyzer.semantic.statuses import PRIORITY_RANK, STORED_STATUSES

_UNKNOWN = ("unknown", "غير معروف")
_UNASSIGNED = ("unassigned", "غير مسند")
_LABEL_KIND = {"status": "status", "status_category": "category", "priority": "priority",
               "assignment_type": "assignment_type", "subtask_status": "subtask_status"}
_BUCKET_ORDER = [name for _, _, name in OVERDUE_BUCKETS]
_STALE_METRICS = frozenset({"stale_count"})
_COMPLETION_TIME_METRICS = frozenset({"completed_late_count", "on_time_rate"})
_COUNT_UNIT = "count"


def _is_ar(lang: str) -> bool:
    return lang.lower().startswith("ar")


def _text(pair: tuple[str, str], lang: str) -> str:
    return pair[1] if _is_ar(lang) else pair[0]


def _local(value: datetime | None, tz: ZoneInfo) -> str | None:
    return value.astimezone(tz).strftime("%Y-%m-%dT%H:%M") if value is not None else None


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1) + 0.0


def _pct(part: float, whole: float) -> float | None:
    return None if not whole else part / whole * 100


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


# ---------------------------------------------------------------------- metrics


def compute_metric(name: str, items: Sequence[DerivedTask], *, distinct_total: int | None = None) -> MetricValue:
    """One metric over the items. `value` is rounded to 1 decimal; None when the denominator is 0 or nothing is known."""
    unit = METRICS[name].unit if name in METRICS else _COUNT_UNIT
    n = len(items)
    open_items = sum(1 for d in items if d.is_open)
    overdue = [d for d in items if d.fact.is_overdue]
    completed = [d for d in items if d.fact.status == "COMPLETED"]
    known = [d for d in completed if d.completed_late is not None]
    value: float | None
    if name == "task_count":
        value = n
    elif name == "open_count":
        value = open_items
    elif name == "completion_rate":
        value = _pct(len(completed), n)
    elif name == "overdue_count":
        value = len(overdue)
    elif name == "overdue_rate":
        value = _pct(len(overdue), open_items)
    elif name == "avg_days_overdue":
        value = _mean([d.days_overdue for d in overdue if d.days_overdue is not None])
    elif name == "max_days_overdue":
        days = [d.days_overdue for d in overdue if d.days_overdue is not None]
        value = max(days) if days else None
    elif name == "avg_progress_pct":
        value = _mean([d.progress_pct for d in items if d.progress_pct is not None])
    elif name == "subtask_completion_rate":
        value = _pct(sum(d.fact.subtasks_done for d in items), sum(d.fact.subtasks_total for d in items))
    elif name == "due_soon_count":
        value = sum(1 for d in items if d.is_due_soon)
    elif name == "late_start_count":
        value = sum(1 for d in items if d.is_late_start)
    elif name == "stale_count":
        value = sum(1 for d in items if d.is_stale is True)
    elif name == "avg_idle_days":
        value = _mean([d.idle_days for d in items if d.idle_days is not None])
    elif name == "max_idle_days":
        days = [d.idle_days for d in items if d.idle_days is not None]
        value = max(days) if days else None
    elif name == "avg_days_in_status":
        value = _mean([d.days_in_status for d in items if d.days_in_status is not None])
    elif name == "completed_count":
        value = len(completed)
    elif name == "completed_late_count":
        value = sum(1 for d in items if d.completed_late is True)
    elif name == "on_time_rate":
        value = _pct(len(known) - sum(1 for d in known if d.completed_late), len(known))
    elif name == "share_pct":
        value = _pct(n, distinct_total) if distinct_total else None
    else:
        value = None
    return MetricValue(name=name, value=_round(value), unit=unit)  # type: ignore[arg-type]


def _subtask_metric(name: str, items: Sequence[DerivedSubtask], distinct_total: int | None = None) -> MetricValue:
    unit = METRICS[name].unit if name in METRICS else _COUNT_UNIT
    if name == "task_count":
        value: float | None = len(items)
    elif name == "overdue_count":
        value = sum(1 for s in items if s.is_overdue)
    elif name == "share_pct":
        value = _pct(len(items), distinct_total) if distinct_total else None
    else:
        value = None
    return MetricValue(name=name, value=_round(value), unit=unit)  # type: ignore[arg-type]


# ---------------------------------------------------------------------- grouping


@dataclass
class _Group:
    key: dict[str, str]
    label: dict[str, str]
    items: list[Any] = field(default_factory=list)
    metrics: dict[str, MetricValue] = field(default_factory=dict)


def _dimension_keys(d: DerivedTask, dim: str, lang: str) -> list[tuple[str, str]]:
    """The (code, label) pairs a task belongs to for one dimension (several for assignees, none for 'not applicable')."""
    f = d.fact
    if dim == "status":
        return [(f.status, label("status", f.status, lang))]
    if dim == "status_category":
        return [(d.category, label("category", d.category, lang))]
    if dim == "priority":
        return [(f.priority, label("priority", f.priority, lang))] if f.priority else [("unknown", _text(_UNKNOWN, lang))]
    if dim == "site":
        return [(f.site_id, f.site_name or _text(_UNKNOWN, lang))] if f.site_id else [("unknown", _text(_UNKNOWN, lang))]
    if dim == "assignee":
        return [(a.id, a.name or a.id) for a in f.assignees] or [("unassigned", _text(_UNASSIGNED, lang))]
    if dim == "assignment_type":
        if f.assignment_type:
            return [(f.assignment_type, label("assignment_type", f.assignment_type, lang))]
        return [("unknown", _text(_UNKNOWN, lang))]
    if dim == "overdue_bucket":
        return [(d.overdue_bucket, d.overdue_bucket)] if d.overdue_bucket else []  # non-overdue tasks have no band
    if dim == "due_date":
        return [(d.due_date_local, d.due_date_local)] if d.due_date_local else [("unknown", _text(_UNKNOWN, lang))]
    return []


def group_items(items: Sequence[DerivedTask], dims: Sequence[str], lang: str) -> list[tuple[dict, dict, list[DerivedTask]]]:
    """Items per group, in first-appearance order. A task with two assignees appears in two groups; with two
    dimensions the key is the cartesian combination."""
    groups: dict[tuple[str, ...], _Group] = {}
    for d in items:
        per_dim = [_dimension_keys(d, dim, lang) for dim in dims]
        for combo in itertools.product(*per_dim):
            code = tuple(c for c, _ in combo)
            group = groups.setdefault(code, _Group(key={dim: c for dim, (c, _) in zip(dims, combo)},
                                                   label={dim: lb for dim, (_, lb) in zip(dims, combo)}))
            group.items.append(d)
    return [(g.key, g.label, g.items) for g in groups.values()]


def _natural(dim: str, code: str) -> Any:
    """Natural position of a group key, or None if the dimension has no natural order."""
    if dim == "status":
        return STORED_STATUSES.index(code) if code in STORED_STATUSES else len(STORED_STATUSES)
    if dim == "priority":
        return PRIORITY_RANK.get(code, len(PRIORITY_RANK))
    if dim == "overdue_bucket":
        return _BUCKET_ORDER.index(code) if code in _BUCKET_ORDER else len(_BUCKET_ORDER)
    if dim == "due_date":
        return (1, "") if code == "unknown" else (0, code)
    return None


def _order_groups(groups: list[_Group], q: ResolvedQuery, dims: Sequence[str], counts: Callable[[_Group], float]) -> list[_Group]:
    """Natural order first (it is also the tie-break), then a stable sort by the requested metric, None last."""
    def natural(g: _Group):
        positions = tuple(p for dim in dims if (p := _natural(dim, g.key[dim])) is not None)
        return positions, -counts(g), tuple(g.label[dim] for dim in dims)

    ordered = sorted(groups, key=natural)
    if q.sort is None:
        return ordered
    by = q.sort.by
    with_value = [g for g in ordered if g.metrics.get(by) is not None and g.metrics[by].value is not None]
    without = [g for g in ordered if g not in with_value]
    with_value.sort(key=lambda g: g.metrics[by].value, reverse=q.sort.direction == "desc")  # stable: ties keep natural order
    return with_value + without


def _group_metrics(q: ResolvedQuery, names: Sequence[str]) -> list[str]:
    wanted = list(names)
    if "status" in q.group_by:  # D-9: a status breakdown always carries the overdue overlay
        for extra in ("task_count", "overdue_count"):
            if extra not in wanted:
                wanted.append(extra)
    return wanted


def _finish_groups(q: ResolvedQuery, groups: list[_Group], dims: Sequence[str]) -> tuple[list[GroupResult], int]:
    ordered = _order_groups(groups, q, dims, lambda g: g.metrics["task_count"].value or 0)
    total = len(ordered)
    if q.limit is not None:
        ordered = ordered[: q.limit]
    shown = [m for m in _group_metrics(q, q.metrics)]
    return [GroupResult(key=g.key, label=g.label, metrics=[g.metrics[m] for m in shown if m in g.metrics])
            for g in ordered], total


def _task_groups(q: ResolvedQuery, items: Sequence[DerivedTask], lang: str) -> tuple[list[GroupResult], int]:
    distinct = len(items)
    needed = list(dict.fromkeys([*_group_metrics(q, q.metrics), "task_count", *([q.sort.by] if q.sort else [])]))
    groups: list[_Group] = []
    for key, labels, members in group_items(items, q.group_by, lang):
        group = _Group(key=key, label=labels, items=list(members))
        group.metrics = {m: compute_metric(m, members, distinct_total=distinct) for m in needed}
        groups.append(group)
    return _finish_groups(q, groups, q.group_by)


# ---------------------------------------------------------------------- rows


def _row(d: DerivedTask, ctx: DeriveContext, lang: str) -> RowResult:
    f = d.fact
    lead = next((a.name for a in f.assignees if a.id == f.lead_id), None) if f.lead_id else None
    return RowResult(
        id=f.id, title=f.title, status=f.status, status_label=label("status", f.status, lang),
        priority=f.priority, priority_label=label("priority", f.priority, lang) if f.priority else None,
        due_at=_local(f.due_at, ctx.tz), start_at=_local(f.start_at, ctx.tz), site_name=f.site_name,
        assignees=[a.name for a in f.assignees], lead_name=lead,
        days_overdue=d.days_overdue, due_in_days=d.due_in_days, idle_days=d.idle_days,
        days_in_status=d.days_in_status, stale_reason=d.stale_reason, progress_pct=d.progress_pct,
        completed_at=_local(f.completed_at, ctx.tz), completed_late=d.completed_late,
    )


def _sort_value(d: DerivedTask, by: str) -> Any:
    f = d.fact
    return {
        "due_at": f.due_at, "start_at": f.start_at, "days_overdue": d.days_overdue, "due_in_days": d.due_in_days,
        "idle_days": d.idle_days, "days_in_status": d.days_in_status, "progress_pct": d.progress_pct,
        "priority": PRIORITY_RANK.get(f.priority or "", len(PRIORITY_RANK)) if f.priority else None,
        "title": f.title.casefold(), "completed_at": f.completed_at,
    }.get(by)


def _sorted_rows(items: Sequence[DerivedTask], q: ResolvedQuery) -> list[DerivedTask]:
    """By `sort.by` (None last); ties by due date then title. Without a sort: due date ascending."""
    by, desc = (q.sort.by, q.sort.direction == "desc") if q.sort and q.sort.by in LIST_SORT_FIELDS else ("due_at", False)
    far = datetime.max.replace(tzinfo=timezone.utc)
    ordered = sorted(items, key=lambda d: (d.fact.due_at or far, d.fact.title.casefold()))  # the tie-break
    with_value = [d for d in ordered if _sort_value(d, by) is not None]
    without = [d for d in ordered if _sort_value(d, by) is None]
    with_value.sort(key=lambda d: _sort_value(d, by), reverse=desc)  # stable, so the tie-break survives reverse=True
    return with_value + without


# ---------------------------------------------------------------------- shared pieces


def _merge_caveats(*sources: Sequence[Caveat]) -> list[Caveat]:
    """Every code at most once per result (the first one wins)."""
    seen: set[str] = set()
    merged: list[Caveat] = []
    for source in sources:
        for caveat in source:
            if caveat.code not in seen:
                seen.add(caveat.code)
                merged.append(caveat)
    return merged


def _compute_caveats(q: ResolvedQuery, items: Sequence[DerivedTask]) -> list[Caveat]:
    caveats: list[Caveat] = []
    if _STALE_METRICS & set(q.metrics):
        unknown = sum(1 for d in items if d.is_stale is None and d.is_open)
        if unknown:
            caveats.append(Caveat(code="stale_unknown", params={"count": unknown}))
    if _COMPLETION_TIME_METRICS & set(q.metrics) or any(f.field == "completed_late" for f in q.filters):
        unknown = sum(1 for d in items if d.fact.status == "COMPLETED" and d.fact.completed_at is None)
        if unknown:
            caveats.append(Caveat(code="completion_time_unknown", params={"count": unknown}))
    return caveats


def _yes_no(q: ResolvedQuery, totals: Sequence[MetricValue]) -> bool | None:
    if not q.yes_no:
        return None
    first = next((m for m in totals if m.unit == _COUNT_UNIT), None)
    return bool(first is not None and first.value is not None and first.value > 0)


def _as_of(as_of: datetime | None, ctx: DeriveContext | None) -> str:
    moment = as_of or (ctx.now if ctx is not None else None)
    return moment.astimezone(timezone.utc).isoformat() if moment is not None else ""


def _interpretation(q: ResolvedQuery, scope: Scope | None, lang: str) -> str:
    return describe.interpretation(q, scope, lang) if scope is not None else ""


def _totals(q: ResolvedQuery, items: Sequence[DerivedTask]) -> list[MetricValue]:
    names = [m for m in q.metrics if m != "share_pct"]
    if "status" in q.group_by:
        for extra in ("task_count", "overdue_count"):
            if extra not in names:
                names.append(extra)
    return [compute_metric(m, items) for m in names]


# ---------------------------------------------------------------------- builders


def build_result(q: ResolvedQuery, items: list[DerivedTask], *, fetch: FetchResult, ctx: DeriveContext, lang: str,
                 scope: Scope | None = None, as_of: datetime | None = None) -> ResultSet:
    """Task rows → metrics / groups / rows."""
    totals = _totals(q, items)
    groups, group_total = _task_groups(q, items, lang) if q.group_by else ([], 0)
    rows: list[RowResult] = []
    if q.shape == "list":
        ordered = _sorted_rows(items, q)
        rows = [_row(d, ctx, lang) for d in (ordered if q.limit is None else ordered[: q.limit])]
    return ResultSet(
        query_index=q.index, section=q.section, topic=q.topic, shape=q.shape, subject=q.subject,
        interpretation=_interpretation(q, scope, lang), totals=totals, groups=groups, group_count_total=group_total,
        rows=rows, subtask_rows=[], row_count_total=len(items), detail=None, yes_no=_yes_no(q, totals),
        caveats=_merge_caveats(q.caveats, fetch.caveats, _compute_caveats(q, items)),
        definitions_used=describe.definitions_for(q), defaults_applied=list(q.defaults_applied),
        data_as_of=_as_of(as_of, ctx),
    )


def _subtask_row(s: DerivedSubtask, ctx: DeriveContext, lang: str) -> SubtaskRow:
    f = s.fact
    return SubtaskRow(id=f.id, title=f.title, status=f.status, status_label=label("subtask_status", f.status, lang),
                      due_at=_local(f.due_at, ctx.tz), assignee=f.assignee.name if f.assignee else None,
                      is_overdue=s.is_overdue, days_overdue=s.days_overdue, parent_title=f.parent_title)


def _subtask_dimension(s: DerivedSubtask, dim: str, lang: str) -> list[tuple[str, str]]:
    f = s.fact
    if dim == "subtask_status":
        return [(f.status, label("subtask_status", f.status, lang))]
    if dim == "parent_task":
        return [(f.parent_id, f.parent_title)]
    if dim == "assignee":
        return [(f.assignee.id, f.assignee.name or f.assignee.id)] if f.assignee else [("unassigned", _text(_UNASSIGNED, lang))]
    return []


def _subtask_sort_value(s: DerivedSubtask, by: str) -> Any:
    f = s.fact
    return {"due_at": f.due_at, "days_overdue": s.days_overdue, "title": f.title.casefold(),
            "priority": PRIORITY_RANK.get(f.parent_priority or "", len(PRIORITY_RANK)) if f.parent_priority else None}.get(by)


def build_subtask_result(q: ResolvedQuery, subtasks: Sequence[DerivedSubtask], *, fetch: FetchResult, ctx: DeriveContext,
                         lang: str, scope: Scope | None = None, as_of: datetime | None = None) -> ResultSet:
    """Subtask rows → metrics (task_count, share_pct, overdue_count) / groups / rows."""
    names = [m for m in q.metrics if m != "share_pct"]
    totals = [_subtask_metric(m, subtasks) for m in names]
    groups: list[GroupResult] = []
    group_total = 0
    if q.group_by:
        buckets: dict[tuple[str, ...], _Group] = {}
        for s in subtasks:
            for combo in itertools.product(*[_subtask_dimension(s, dim, lang) for dim in q.group_by]):
                code = tuple(c for c, _ in combo)
                group = buckets.setdefault(code, _Group(key={d: c for d, (c, _) in zip(q.group_by, combo)},
                                                        label={d: lb for d, (_, lb) in zip(q.group_by, combo)}))
                group.items.append(s)
        needed = list(dict.fromkeys([*q.metrics, "task_count", *([q.sort.by] if q.sort else [])]))
        for group in buckets.values():
            group.metrics = {m: _subtask_metric(m, group.items, len(subtasks)) for m in needed}
        groups, group_total = _finish_groups(q, list(buckets.values()), q.group_by)
    rows: list[SubtaskRow] = []
    if q.shape == "list":
        far = datetime.max.replace(tzinfo=timezone.utc)
        by, desc = (q.sort.by, q.sort.direction == "desc") if q.sort and q.sort.by in LIST_SORT_FIELDS else ("due_at", False)
        ordered = sorted(subtasks, key=lambda s: (s.fact.due_at or far, s.fact.title.casefold()))
        present = [s for s in ordered if _subtask_sort_value(s, by) is not None]
        absent = [s for s in ordered if _subtask_sort_value(s, by) is None]
        present.sort(key=lambda s: _subtask_sort_value(s, by), reverse=desc)
        chosen = present + absent
        rows = [_subtask_row(s, ctx, lang) for s in (chosen if q.limit is None else chosen[: q.limit])]
    return ResultSet(
        query_index=q.index, section=q.section, topic=q.topic, shape=q.shape, subject="subtask",
        interpretation=_interpretation(q, scope, lang), totals=totals, groups=groups, group_count_total=group_total,
        rows=[], subtask_rows=rows, row_count_total=len(subtasks), detail=None, yes_no=_yes_no(q, totals),
        caveats=_merge_caveats(q.caveats, fetch.caveats), definitions_used=describe.definitions_for(q),
        defaults_applied=list(q.defaults_applied), data_as_of=_as_of(as_of, ctx),
    )


def _counts_metric(name: str, value: float | None) -> MetricValue:
    unit = METRICS[name].unit if name in METRICS else _COUNT_UNIT
    return MetricValue(name=name, value=_round(value), unit=unit)  # type: ignore[arg-type]


def build_result_from_counts(q: ResolvedQuery, fetch: FetchResult, *, lang: str, scope: Scope | None = None,
                             as_of: datetime | None = None) -> ResultSet:
    """R3a (one by-status call) and R3b (counts per priority / site / assignee) from the board's own counts."""
    base = fetch.counts.get("base")
    if base is None:
        raise ValueError("an aggregate plan needs a 'base' counts call")
    if q.shape == "breakdown":
        totals, groups, group_total, row_total = _grouped_counts(q, fetch, base, lang)
    else:
        buckets = {item.key: item.count for item in base.items}
        total = base.total if base.total is not None else sum(buckets.values())
        completed = buckets.get("COMPLETED", 0)  # 0 when the call excluded completed tasks (open only)
        overdue = buckets.get("OVER_DUE", 0)
        open_count = total - completed
        values = {"task_count": total, "open_count": open_count, "completion_rate": _pct(completed, total),
                  "overdue_count": overdue, "overdue_rate": _pct(overdue, open_count)}
        totals = [_counts_metric(m, values.get(m)) for m in q.metrics if m != "share_pct"]
        groups, group_total, row_total = [], 0, int(total)
    defaults = [d for d in q.defaults_applied if d != "drafts_excluded"]  # the board's counts include drafts (D-25 exception)
    definitions = [d for d in describe.definitions_for(q) if d != "drafts_excluded"] + ["aggregate_counts"]
    return ResultSet(
        query_index=q.index, section=q.section, topic=q.topic, shape=q.shape, subject=q.subject,
        interpretation=_interpretation(q, scope, lang), totals=totals, groups=groups, group_count_total=group_total,
        rows=[], subtask_rows=[], row_count_total=row_total, detail=None, yes_no=_yes_no(q, totals),
        caveats=_merge_caveats(q.caveats, fetch.caveats), definitions_used=definitions, defaults_applied=defaults,
        data_as_of=_as_of(as_of, None),
    )


def _grouped_counts(q: ResolvedQuery, fetch: FetchResult, base: CountsResult, lang: str):
    dim = q.group_by[0]
    overdue_by_key = {i.key: i.count for i in fetch.counts["overdue"].items} if "overdue" in fetch.counts else None
    total_call = fetch.counts.get("total")
    sum_of_groups = sum(i.count for i in base.items)
    denominator = total_call.total if (total_call is not None and total_call.total is not None) else sum_of_groups
    groups: list[_Group] = []
    for item in base.items:
        label_text = label(_LABEL_KIND[dim], item.key, lang) if dim == "priority" else item.label
        overdue = item.count if overdue_by_key is None else overdue_by_key.get(item.key, 0)
        values = {"task_count": item.count, "overdue_count": overdue, "share_pct": _pct(item.count, denominator)}
        needed = list(dict.fromkeys([*q.metrics, "task_count", *([q.sort.by] if q.sort else [])]))
        group = _Group(key={dim: item.key}, label={dim: label_text})
        group.metrics = {m: _counts_metric(m, values.get(m)) for m in needed}
        groups.append(group)
    shown, group_total = _finish_groups(q, groups, q.group_by)
    overdue_total = sum(item.count if overdue_by_key is None else overdue_by_key.get(item.key, 0) for item in base.items)
    totals_values = {"task_count": denominator, "overdue_count": overdue_total}
    totals = [_counts_metric(m, totals_values.get(m)) for m in q.metrics if m != "share_pct"]
    return totals, shown, group_total, int(denominator)


def build_detail_result(q: ResolvedQuery, fetch: FetchResult, ctx: DeriveContext, lang: str, *,
                        scope: Scope | None = None, as_of: datetime | None = None) -> ResultSet:
    """R1: one task in detail."""
    if fetch.detail is None:
        raise ValueError("a detail result needs the task's details")
    detail = fetch.detail
    task = derive(detail.task, ctx)
    far = datetime.max.replace(tzinfo=timezone.utc)
    subtasks = sorted((derive_subtask(s, ctx) for s in detail.subtasks), key=lambda s: s.fact.due_at or far)
    f = detail.task
    totals = [
        MetricValue(name="progress_pct", value=_round(task.progress_pct), unit="pct"),
        MetricValue(name="subtasks_done", value=float(f.subtasks_done), unit="count"),
        MetricValue(name="subtasks_total", value=float(f.subtasks_total), unit="count"),
        MetricValue(name="checklist_done", value=float(f.checklist_done), unit="count"),
        MetricValue(name="checklist_total", value=float(f.checklist_total), unit="count"),
        MetricValue(name="days_overdue", value=None if task.days_overdue is None else float(task.days_overdue), unit="days"),
    ]
    result = DetailResult(
        task=_row(task, ctx, lang), description=detail.description,
        subtasks=[_subtask_row(s, ctx, lang) for s in subtasks],
        subtasks_done=f.subtasks_done, subtasks_total=f.subtasks_total,
        checklist_done=f.checklist_done, checklist_total=f.checklist_total,
        last_activity_at=_local(f.last_activity_at, ctx.tz), status_since=_local(f.status_since, ctx.tz),
        activity_count=f.activity_count,
    )
    return ResultSet(
        query_index=q.index, section=q.section, topic=q.topic, shape="detail", subject=q.subject,
        interpretation=_interpretation(q, scope, lang), totals=totals, groups=[], group_count_total=0, rows=[],
        subtask_rows=[], row_count_total=1, detail=result, yes_no=None,
        caveats=_merge_caveats(q.caveats, fetch.caveats), definitions_used=describe.definitions_for(q),
        defaults_applied=list(q.defaults_applied), data_as_of=_as_of(as_of, ctx),
    )
