from __future__ import annotations

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.models.request import (
    AnalyticsQuery,
    AnalyticsRequest,
    CanonicalQuery,
    CanonicalRequest,
    Filter,
    Sort,
    TimeWindow,
    UnderstandContext,
)
from app.modules.tasks_analyzer.semantic.roles import scope_for
from app.modules.tasks_analyzer.topics import overdue_stale, status_progress
from app.modules.tasks_analyzer.understanding.canonicalizer import canonicalize
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from app.modules.tasks_analyzer.understanding.validator import coerce_and_validate


def ctx(role: str = "EMPLOYER") -> UnderstandContext:
    return UnderstandContext(now=FIXTURE_NOW, timezone="Africa/Cairo", locale="en-US",
                             role_scope=scope_for(role), week_start="sunday")


def flt(field: str, op: str, *values: str) -> Filter:
    return Filter(field=field, op=op, values=list(values))


def tw(preset: str, on: str = "scheduled", n_days=None) -> TimeWindow:
    return TimeWindow(on=on, preset=preset, n_days=n_days, from_date=None, to_date=None)


def query(**overrides) -> AnalyticsQuery:
    base = dict(topic="status_progress", shape="metric", subject="task", metrics=[], filters=[], time_window=None,
                group_by=[], sort=None, limit=None, target_task=None, stale_after_days=None, yes_no=False)
    base.update(overrides)
    return AnalyticsQuery(**base)


def request(*queries: AnalyticsQuery, **overrides) -> AnalyticsRequest:
    base = dict(queries=list(queries), is_follow_up=False, needs_clarification=False, clarification_question=None,
                out_of_scope=False, out_of_scope_reason=None, confidence=0.9)
    base.update(overrides)
    return AnalyticsRequest(**base)


def canon(*queries: AnalyticsQuery, role: str = "EMPLOYER", **overrides) -> CanonicalRequest:
    return canonicalize(request(*queries, **overrides), ctx(role), language="en", source_text="q")


def one(*args, **kwargs) -> CanonicalQuery:
    result = canon(*args, **kwargs)
    assert len(result.queries) == 1
    return result.queries[0]


def has(q: CanonicalQuery, field: str, op: str, values: list[str], origin: str | None = None) -> bool:
    return any(f.field == field and f.op == op and f.values == values and (origin is None or f.origin == origin)
               for f in q.filters)


# ------------------------------------------------------------------ defaults (one test per code)


def test_default_summary_expanded():
    status = canon(query(shape="summary", topic="status_progress"))
    assert [q.section for q in status.queries] == [s.section for s in status_progress.SUMMARY_PRESET]
    assert len(status.queries) == 4 and status.summary_topic == "status_progress"
    assert all("summary_expanded" in q.defaults_applied for q in status.queries)
    assert [q.index for q in status.queries] == [0, 1, 2, 3]

    overdue = canon(query(shape="summary", topic="overdue_stale"))
    assert [q.section for q in overdue.queries] == ["headline", "by_priority", "oldest", "due_soon", "stale"]
    assert overdue.summary_topic == "overdue_stale"

    # inherited filters keep origin "llm"; the preset's own filters are "default"; the window is inherited
    scoped = canon(query(shape="summary", topic="status_progress", filters=[flt("site", "in", "Maadi")],
                         time_window=tw("this_week")))
    for q in scoped.queries:
        assert has(q, "site", "in", ["Maadi"], origin="llm"), q.section
    headline = next(q for q in scoped.queries if q.section == "headline")
    assert headline.time_window.preset == "this_week"
    today = next(q for q in scoped.queries if q.section == "today")
    assert today.time_window.preset == "today"  # the section's own window wins
    assert has(today, "status_category", "in", ["open"], origin="default")
    assert (today.sort.by, today.sort.direction, today.limit) == ("due_at", "asc", 5)
    in_review = next(q for q in scoped.queries if q.section == "in_review")
    assert has(in_review, "status_category", "in", ["in_review"], origin="default")
    stale = next(q for q in canon(query(shape="summary", topic="overdue_stale")).queries if q.section == "oldest")
    assert (stale.sort.by, stale.limit) == ("days_overdue", 5)


def test_default_metrics():
    assert one(query(shape="metric")).metrics == ["task_count"]
    assert one(query(shape="breakdown", group_by=["site"])).metrics[:2] == ["task_count", "share_pct"]
    assert one(query(shape="list")).metrics == ["task_count"]
    assert "default_metrics" in one(query(shape="metric")).defaults_applied
    assert one(query(shape="detail", target_task="X")).metrics == []  # nothing to count in a detail question
    kept = one(query(shape="metric", metrics=["completion_rate"]))
    assert kept.metrics == ["completion_rate"] and "default_metrics" not in kept.defaults_applied


def test_default_group_by():
    assert one(query(shape="breakdown", topic="status_progress")).group_by == ["status"]
    assert one(query(shape="breakdown", topic="overdue_stale")).group_by == ["priority"]
    assert "default_group_by" in one(query(shape="breakdown")).defaults_applied
    given = one(query(shape="breakdown", group_by=["site"]))
    assert given.group_by == ["site"] and "default_group_by" not in given.defaults_applied


def test_default_status_overlay():
    q = one(query(shape="breakdown", group_by=["status"], metrics=["task_count"]))
    assert q.metrics == ["task_count", "overdue_count"] and "status_overlay" in q.defaults_applied
    already = one(query(shape="breakdown", group_by=["status"], metrics=["overdue_count", "task_count"]))
    assert already.metrics == ["overdue_count", "task_count"] and "status_overlay" not in already.defaults_applied
    other = one(query(shape="breakdown", group_by=["site"], metrics=["task_count"]))
    assert "overdue_count" not in other.metrics


def test_default_limit():
    assert one(query(shape="list")).limit == 10
    assert "default_limit" in one(query(shape="list")).defaults_applied
    assert one(query(shape="list", limit=3)).limit == 3
    assert one(query(shape="metric")).limit is None
    assert one(query(shape="breakdown", group_by=["site"])).limit is None


def test_default_sort():
    overdue = one(query(shape="list", topic="overdue_stale", filters=[flt("is_overdue", "is_true")]))
    assert (overdue.sort.by, overdue.sort.direction) == ("days_overdue", "desc")
    stale = one(query(shape="list", topic="overdue_stale", filters=[flt("is_stale", "is_true")]))
    assert (stale.sort.by, stale.sort.direction) == ("idle_days", "desc")
    stuck = one(query(shape="list", topic="overdue_stale", filters=[flt("days_in_status", "gt", "5")]))
    assert (stuck.sort.by, stuck.sort.direction) == ("days_in_status", "desc")
    plain = one(query(shape="list"))
    assert (plain.sort.by, plain.sort.direction) == ("due_at", "asc")
    both = one(query(shape="list", topic="overdue_stale", filters=[flt("is_stale", "is_true"), flt("is_overdue", "is_true")]))
    assert both.sort.by == "days_overdue"  # overdue wins over stale
    breakdown = one(query(shape="breakdown", group_by=["site"], metrics=["overdue_count", "task_count"]))
    assert (breakdown.sort.by, breakdown.sort.direction) == ("overdue_count", "desc")
    assert "default_sort" in breakdown.defaults_applied
    given = one(query(shape="list", sort=Sort(by="priority", direction="asc")))
    assert given.sort.by == "priority" and "default_sort" not in given.defaults_applied
    assert one(query(shape="metric")).sort is None


def test_default_implied_overdue():
    q = one(query(shape="list", topic="overdue_stale", filters=[flt("days_overdue", "gt", "3")]))
    assert has(q, "is_overdue", "is_true", [], origin="default") and "implied_overdue" in q.defaults_applied
    assert q.sort.by == "days_overdue"  # and the default sort follows from it
    explicit = one(query(shape="list", topic="overdue_stale",
                         filters=[flt("days_overdue", "gt", "3"), flt("is_overdue", "is_true")]))
    assert "implied_overdue" not in explicit.defaults_applied
    assert sum(1 for f in explicit.filters if f.field == "is_overdue") == 1


def test_default_implied_stale():
    q = one(query(shape="list", topic="overdue_stale", stale_after_days=7))
    assert has(q, "is_stale", "is_true", [], origin="default") and "implied_stale" in q.defaults_applied
    assert q.stale_after_days == 7 and q.sort.by == "idle_days"
    explicit = one(query(shape="list", topic="overdue_stale", stale_after_days=7, filters=[flt("is_stale", "is_true")]))
    assert "implied_stale" not in explicit.defaults_applied


def test_default_open_only():
    q = one(query(shape="metric", topic="overdue_stale", metrics=["overdue_count"]))
    assert has(q, "status_category", "in", ["open"], origin="default") and "open_only" in q.defaults_applied
    # not added when the metric is about completion ...
    for metric in ("completed_late_count", "completed_count", "on_time_rate"):
        assert not any(f.field == "status_category" for f in one(query(topic="overdue_stale", metrics=[metric])).filters)
    # ... when a status or status_category filter exists ...
    assert "open_only" not in one(query(topic="overdue_stale", filters=[flt("status", "in", "ON_HOLD")])).defaults_applied
    assert "open_only" not in one(query(topic="overdue_stale", filters=[flt("status_category", "in", "in_review")])).defaults_applied
    # ... when the window is about completion time ...
    assert "open_only" not in one(query(topic="overdue_stale", time_window=tw("this_month", on="completed_date"))).defaults_applied
    # ... and never for status_progress
    assert "open_only" not in one(query(topic="status_progress", metrics=["task_count"])).defaults_applied


def test_default_drafts_excluded():
    q = one(query(shape="metric"))
    assert has(q, "is_draft", "is_false", [], origin="default") and "drafts_excluded" in q.defaults_applied
    asked = one(query(shape="metric", filters=[flt("is_draft", "is_true")]))
    assert "drafts_excluded" not in asked.defaults_applied
    assert [f.op for f in asked.filters if f.field == "is_draft"] == ["is_true"]


def test_default_me_is_all_only_for_employer():
    mine = [flt("assignee", "in", "@me"), flt("lead", "in", "@me"), flt("site", "in", "Maadi")]
    employer = one(query(shape="list", filters=mine), role="EMPLOYER")
    assert [f.field for f in employer.filters if f.origin == "llm"] == ["site"]
    assert "me_is_all" in employer.defaults_applied
    for role in ("SUPER_ADMIN", "HEAD_OF_OPERATION", "SITE_SUPERVISOR", "USER"):
        other = one(query(shape="list", filters=mine), role=role)
        assert [f.field for f in other.filters if f.origin == "llm"] == ["assignee", "lead", "site"], role
        assert "me_is_all" not in other.defaults_applied
    # only a filter whose ONLY value is @me is dropped
    mixed = one(query(shape="list", filters=[flt("assignee", "in", "@me", "Sara")]), role="EMPLOYER")
    assert [f.values for f in mixed.filters if f.field == "assignee"] == [["@me", "Sara"]]


def test_default_no_follow_up():
    result = canon(query(shape="metric"), is_follow_up=True)
    assert result.is_follow_up is False and "no_follow_up" in result.queries[0].defaults_applied
    assert "no_follow_up" not in one(query(shape="metric")).defaults_applied


# ------------------------------------------------------------------ the rest of the contract


def test_canonical_request_fields():
    result = canonicalize(request(query(shape="metric"), confidence=0.7), ctx(), language="ar", source_text="كم مهمة؟")
    assert (result.language, result.source_text, result.confidence, result.summary_topic) == ("ar", "كم مهمة؟", 0.7, None)
    assert result.queries[0].section is None and result.queries[0].subject == "task"
    two = canon(query(shape="metric", topic="overdue_stale", metrics=["overdue_count"]),
                query(shape="list", topic="overdue_stale", filters=[flt("is_stale", "is_true")]))
    assert [q.index for q in two.queries] == [0, 1]


def test_the_llms_own_values_are_never_overwritten():
    q = one(query(shape="list", topic="overdue_stale", metrics=["task_count"], limit=3,
                  filters=[flt("priority", "in", "URGENT")], sort=Sort(by="priority", direction="asc"),
                  time_window=tw("next_n_days", on="due_date", n_days=2)))
    assert q.limit == 3 and q.sort.by == "priority" and q.time_window.n_days == 2
    assert has(q, "priority", "in", ["URGENT"], origin="llm")


# ------------------------------------------------------------------ idempotency


def as_request(canonical: CanonicalRequest) -> AnalyticsRequest:
    """The canonical request written back as an LLM-style request (summaries are already expanded)."""
    queries = [
        AnalyticsQuery(
            topic=q.topic, shape=q.shape, subject=q.subject, metrics=list(q.metrics),  # type: ignore[arg-type]
            filters=[Filter(field=f.field, op=f.op, values=list(f.values)) for f in q.filters],  # type: ignore[arg-type]
            time_window=q.time_window, group_by=list(q.group_by), sort=q.sort, limit=q.limit,
            target_task=q.target_task, stale_after_days=q.stale_after_days, yes_no=q.yes_no,
        )
        for q in canonical.queries
    ]
    return request(*queries, confidence=canonical.confidence)


def shape_of(q: CanonicalQuery) -> dict:
    data = q.model_dump(exclude={"defaults_applied", "section", "index"})
    data["filters"] = [(f["field"], f["op"], tuple(f["values"])) for f in data["filters"]]
    return data


def test_canonicalizer_idempotent():
    requests: list[tuple[str, AnalyticsRequest]] = [(s.id, s.output) for s in load_fewshots("A") if s.output.queries]
    requests.append(("summary-overdue", request(query(shape="summary", topic="overdue_stale", filters=[flt("site", "in", "Maadi")]))))
    requests.append(("summary-progress", request(query(shape="summary", topic="status_progress", time_window=tw("this_week")))))
    requests.append(("employer-me", request(query(shape="list", topic="overdue_stale", filters=[flt("assignee", "in", "@me")]))))
    requests.append(("stale", request(query(shape="list", topic="overdue_stale", stale_after_days=7))))
    requests.append(("status-breakdown", request(query(shape="breakdown", group_by=["status"], metrics=["task_count"]))))
    for name, req in requests:
        coerced = coerce_and_validate(req, ctx())[0]
        first = canonicalize(coerced, ctx(), language="en", source_text="q")
        second = canonicalize(as_request(first), ctx(), language="en", source_text="q")
        assert [q.defaults_applied for q in second.queries] == [[] for _ in second.queries], (name, second.queries)
        assert [shape_of(q) for q in second.queries] == [shape_of(q) for q in first.queries], name
