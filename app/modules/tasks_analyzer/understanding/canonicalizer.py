"""Turns a validated AnalyticsRequest into a CanonicalRequest: summaries expanded, documented defaults applied.

Every default adds a code to the query's `defaults_applied`; added filters carry `origin="default"`. Running the
canonicalizer on its own output adds nothing (idempotent).
"""
from __future__ import annotations

from app.modules.tasks_analyzer.models.request import (
    AnalyticsQuery,
    AnalyticsRequest,
    CanonicalFilter,
    CanonicalQuery,
    CanonicalRequest,
    Sort,
    TimeWindow,
    UnderstandContext,
)
from app.modules.tasks_analyzer.topics import TOPIC_PACKS
from app.modules.tasks_analyzer.topics.status_progress import SectionSpec

_COMPLETION_METRICS = frozenset({"completed_count", "completed_late_count", "on_time_rate"})


def _llm_filters(q: AnalyticsQuery) -> list[CanonicalFilter]:
    return [CanonicalFilter(field=f.field, op=f.op, values=list(f.values), origin="llm") for f in q.filters]


def _base_query(q: AnalyticsQuery) -> CanonicalQuery:
    return CanonicalQuery(
        index=0, topic=q.topic, shape=q.shape, subject=q.subject,  # type: ignore[arg-type]  (summary handled apart)
        metrics=list(q.metrics), filters=_llm_filters(q),
        time_window=q.time_window.model_copy(deep=True) if q.time_window else None,
        group_by=list(q.group_by), sort=q.sort.model_copy(deep=True) if q.sort else None, limit=q.limit,
        target_task=q.target_task, stale_after_days=q.stale_after_days, yes_no=q.yes_no,
        section=None, defaults_applied=[],
    )


def _section_query(q: AnalyticsQuery, spec: SectionSpec) -> CanonicalQuery:
    """One section of a summary preset. It inherits the summary query's filters and (if it has none) its window."""
    filters = [CanonicalFilter(field=f, op=op, values=list(values), origin="default") for f, op, values in spec.filters]
    filters += _llm_filters(q)
    if spec.time_window is not None:
        window: TimeWindow | None = TimeWindow(
            on=spec.time_window["on"], preset=spec.time_window["preset"],
            n_days=spec.time_window.get("n_days"), from_date=spec.time_window.get("from_date"),
            to_date=spec.time_window.get("to_date"),
        )
    else:
        window = q.time_window.model_copy(deep=True) if q.time_window else None
    return CanonicalQuery(
        index=0, topic=q.topic, shape=spec.shape, subject="task", metrics=list(spec.metrics), filters=filters,
        time_window=window, group_by=list(spec.group_by),
        sort=Sort(by=spec.sort[0], direction=spec.sort[1]) if spec.sort else None,  # type: ignore[arg-type]
        limit=spec.limit, target_task=None, stale_after_days=None, yes_no=False,
        section=spec.section, defaults_applied=["summary_expanded"],
    )


def _has(q: CanonicalQuery, field: str, op: str | None = None) -> bool:
    return any(f.field == field and (op is None or f.op == op) for f in q.filters)


def _add_filter(q: CanonicalQuery, field: str, op: str, values: list[str]) -> None:
    q.filters.append(CanonicalFilter(field=field, op=op, values=values, origin="default"))


def _apply_defaults(q: CanonicalQuery, ctx: UnderstandContext, *, was_follow_up: bool) -> None:
    applied = q.defaults_applied
    pack = TOPIC_PACKS[q.topic]

    if was_follow_up:
        applied.append("no_follow_up")

    if not ctx.role_scope.user_is_assignee:  # EMPLOYER: "my tasks" means everything (D-5)
        kept = [f for f in q.filters if not (f.field in ("assignee", "lead") and f.values == ["@me"])]
        if len(kept) != len(q.filters):
            q.filters = kept
            applied.append("me_is_all")

    if not q.metrics:
        default = {"metric": ["task_count"], "breakdown": ["task_count", "share_pct"], "list": ["task_count"]}.get(q.shape)
        if default:
            q.metrics = default
            applied.append("default_metrics")

    if q.shape == "breakdown" and not q.group_by:
        q.group_by = [pack.DEFAULT_BREAKDOWN_DIMENSION]
        applied.append("default_group_by")

    if "status" in q.group_by and "overdue_count" not in q.metrics:  # D-9: status counts carry the overdue overlay
        q.metrics.append("overdue_count")
        applied.append("status_overlay")

    if _has(q, "days_overdue") and not _has(q, "is_overdue"):
        _add_filter(q, "is_overdue", "is_true", [])
        applied.append("implied_overdue")

    if q.stale_after_days is not None and not _has(q, "is_stale"):
        _add_filter(q, "is_stale", "is_true", [])
        applied.append("implied_stale")

    if (
        q.topic == "overdue_stale"
        and not _has(q, "status") and not _has(q, "status_category")
        and not (q.time_window and q.time_window.on == "completed_date")
        and not _COMPLETION_METRICS.intersection(q.metrics)
    ):
        _add_filter(q, "status_category", "in", ["open"])
        applied.append("open_only")

    if q.shape == "list" and q.limit is None:
        q.limit = 10
        applied.append("default_limit")

    if q.sort is None:
        if q.shape == "list":
            if _has(q, "is_overdue", "is_true"):
                q.sort = Sort(by="days_overdue", direction="desc")
            elif _has(q, "is_stale", "is_true"):
                q.sort = Sort(by="idle_days", direction="desc")
            elif _has(q, "days_in_status"):
                q.sort = Sort(by="days_in_status", direction="desc")
            else:
                q.sort = Sort(by="due_at", direction="asc")
            applied.append("default_sort")
        elif q.shape == "breakdown" and q.metrics:
            q.sort = Sort(by=q.metrics[0], direction="desc")
            applied.append("default_sort")

    if not _has(q, "is_draft"):  # D-25: drafts are excluded unless asked
        _add_filter(q, "is_draft", "is_false", [])
        applied.append("drafts_excluded")


def canonicalize(req: AnalyticsRequest, ctx: UnderstandContext, *, language: str, source_text: str) -> CanonicalRequest:
    queries: list[CanonicalQuery] = []
    summary_topic: str | None = None
    for q in req.queries:
        if q.shape == "summary":
            summary_topic = summary_topic or q.topic
            queries.extend(_section_query(q, spec) for spec in TOPIC_PACKS[q.topic].SUMMARY_PRESET)
        else:
            queries.append(_base_query(q))
    for index, query in enumerate(queries):
        query.index = index
        _apply_defaults(query, ctx, was_follow_up=req.is_follow_up)
    return CanonicalRequest(
        language="ar" if language == "ar" else "en", source_text=source_text, is_follow_up=False,
        summary_topic=summary_topic, confidence=req.confidence, queries=queries,
    )
