from __future__ import annotations

from app.modules.tasks_analyzer.models.resolved import (
    ResolvedFilter,
    ResolvedQuery,
    ResolvedWindow,
    Scope,
)
from app.modules.tasks_analyzer.planning.pushdown import (
    completed_only,
    is_completion_question,
    push_filters,
)
from app.modules.tasks_analyzer.semantic.statuses import STORED_STATUSES, statuses_for_category

A, B, C = "site-a", "site-b", "site-c"


def rf(field: str, op: str, *values: str, origin: str = "llm") -> ResolvedFilter:
    return ResolvedFilter(field=field, op=op, values=list(values), labels=list(values), origin=origin)  # type: ignore[arg-type]


def window(on: str = "scheduled", preset: str = "this_week") -> ResolvedWindow:
    return ResolvedWindow(on=on, preset=preset, start=None, end=None, label_en="", label_ar="")


def rq(**overrides) -> ResolvedQuery:
    base = dict(index=0, section=None, topic="status_progress", shape="list", subject="task", metrics=["task_count"],
                filters=[], window=None, group_by=[], sort=None, limit=None, yes_no=False, target_task=None,
                stale_after_days=14, defaults_applied=[], caveats=[])
    base.update(overrides)
    return ResolvedQuery(**base)


def scope(kind: str = "all", site_ids: list[str] | None = None, user_id: str = "u1") -> Scope:
    return Scope(role="EMPLOYER", kind=kind, user_id=user_id, employer_id="e1",  # type: ignore[arg-type]
                 site_ids=site_ids, assignee_id=user_id if kind == "own" else None)


def push(q: ResolvedQuery, sc: Scope | None = None):
    return push_filters(q, sc or scope())


def body(q: ResolvedQuery, sc: Scope | None = None) -> dict:
    return push(q, sc).filter.to_body()


# ------------------------------------------------------------------ the spec's tests


def test_push_single_status():
    result = push(rq(filters=[rf("status", "in", "ON_HOLD")]))
    assert result.filter.status == "ON_HOLD" and result.filter.excludeStatuses is None
    assert result.pushed_fields == ["status"] and result.residual_fields == []


def test_push_open_category():
    result = push(rq(filters=[rf("status_category", "in", "open")]))
    assert result.filter.excludeStatuses == ["COMPLETED"] and result.filter.status is None
    assert result.pushed_fields == ["status_category"]


def test_push_in_review_category():
    result = push(rq(filters=[rf("status_category", "in", "in_review")]))
    assert result.filter.excludeStatuses == sorted(set(STORED_STATUSES) - statuses_for_category("in_review"))
    assert result.filter.status is None


def test_push_overdue_with_status():
    result = push(rq(filters=[rf("is_overdue", "is_true"), rf("status", "in", "NOT_STARTED")]))
    assert result.filter.status == "OVER_DUE" and result.filter.excludeStatuses is None
    assert "status" in result.residual_fields and "status" not in result.pushed_fields
    assert "is_overdue" in result.pushed_fields


def test_push_multi_site():
    assert body(rq(filters=[rf("site", "in", A, B)])) == {"siteIds": [A, B]}
    assert push(rq(filters=[rf("site", "in", A, B)])).pushed_fields == ["site"]


def test_push_multi_assignee():
    result = push(rq(filters=[rf("assignee", "in", "e1", "e2")]))
    assert result.assignee_ids == ["e1", "e2"] and result.filter.assigneeEmployeeId is None
    assert result.residual_fields == ["assignee"]  # no single server filter: served by one call per id


def test_push_scope_sites_intersection():
    result = push(rq(filters=[rf("site", "in", B)]), scope("sites", [A, B, C]))
    assert result.filter.siteIds == [B] and result.pushed_fields == ["site"]


def test_push_scope_own():
    result = push(rq(), scope("own", user_id="user-7"))
    assert result.filter.assigneeEmployeeId == "user-7" and result.assignee_ids == []


def test_push_completed_only():
    q = rq(metrics=["completed_count"], window=window("completed_date", "this_week"))
    result = push(q)
    assert result.filter.status == "COMPLETED"
    assert completed_only(q) is True


# ------------------------------------------------------------------ extras (not in the P05 test table)


def test_nothing_to_push_gives_an_empty_filter():
    result = push(rq())
    assert result.filter.to_body() == {} and result.assignee_ids == []
    assert result.pushed_fields == [] and result.residual_fields == []


def test_status_arithmetic():
    # not_in COMPLETED is the same as "open"
    assert body(rq(filters=[rf("status", "not_in", "COMPLETED")])) == {"excludeStatuses": ["COMPLETED"]}
    # in + category intersect; a single survivor becomes the status
    both = rq(filters=[rf("status", "in", "ON_HOLD", "COMPLETED"), rf("status_category", "in", "open")])
    assert body(both) == {"status": "ON_HOLD"}
    assert push(both).pushed_fields == ["status", "status_category"]
    # one category with one member
    assert body(rq(filters=[rf("status_category", "in", "paused")])) == {"status": "ON_HOLD"}
    # several statuses: exclude the rest
    two = body(rq(filters=[rf("status", "in", "NOT_STARTED", "IN_PROGRESS")]))
    assert two == {"excludeStatuses": sorted(set(STORED_STATUSES) - {"NOT_STARTED", "IN_PROGRESS"})}
    # a category removed from "open"
    assert body(rq(filters=[rf("status_category", "in", "open"), rf("status_category", "not_in", "paused")])) == {
        "excludeStatuses": sorted(set(STORED_STATUSES) - (set(STORED_STATUSES) - {"COMPLETED"} - {"ON_HOLD"}))}
    # contradictory constraints exclude everything (an empty result, not "no filter")
    nothing = body(rq(filters=[rf("status", "in", "COMPLETED"), rf("status_category", "in", "open")]))
    assert nothing == {"excludeStatuses": sorted(STORED_STATUSES)}
    # everything allowed = nothing to push, and the filters count as applied
    allowed = push(rq(filters=[rf("status", "in", *STORED_STATUSES)]))
    assert allowed.filter.to_body() == {} and allowed.pushed_fields == ["status"]


def test_overdue_filters():
    assert body(rq(filters=[rf("is_overdue", "is_true")])) == {"status": "OVER_DUE"}
    false = push(rq(filters=[rf("is_overdue", "is_false")]))
    assert false.filter.to_body() == {} and false.residual_fields == ["is_overdue"]  # no "not overdue" filter exists
    # OVER_DUE wins over a status category: that category is applied client-side
    both = push(rq(filters=[rf("is_overdue", "is_true"), rf("status_category", "in", "open")]))
    assert both.filter.to_body() == {"status": "OVER_DUE"} and both.residual_fields == ["status_category"]
    # a field counts as pushed only if ALL its filters are
    mixed = push(rq(filters=[rf("is_overdue", "is_true"), rf("is_overdue", "is_false")]))
    assert mixed.pushed_fields == [] and mixed.residual_fields == ["is_overdue"]


def test_priority_and_title():
    assert body(rq(filters=[rf("priority", "in", "URGENT")])) == {"priority": "URGENT"}
    many = push(rq(filters=[rf("priority", "in", "URGENT", "HIGH")]))
    assert many.filter.priority is None and many.residual_fields == ["priority"]
    assert push(rq(filters=[rf("priority", "not_in", "LOW")])).residual_fields == ["priority"]
    assert body(rq(filters=[rf("title", "contains", "pump")])) == {"search": "pump"}
    long = push(rq(filters=[rf("title", "contains", "x" * 150)]))
    assert long.pushed_fields == ["title"] and len(long.filter.to_body()["search"]) == 100  # truncated by the client model


def test_assignee_rules():
    assert body(rq(filters=[rf("assignee", "in", "e1")])) == {"assigneeEmployeeId": "e1"}
    # a second assignee filter cannot also be a server filter
    two = push(rq(filters=[rf("assignee", "in", "e1"), rf("assignee", "in", "e2")]))
    assert two.filter.assigneeEmployeeId == "e1" and two.residual_fields == ["assignee"]
    # one id, then a multi-id filter: the single id already uses the server filter
    third = push(rq(filters=[rf("assignee", "in", "e1"), rf("assignee", "in", "e2", "e3")]))
    assert third.assignee_ids == [] and third.filter.assigneeEmployeeId == "e1"
    # lead is always client-side (cards only carry a lead flag)
    lead = push(rq(filters=[rf("lead", "in", "e1")]))
    assert lead.filter.to_body() == {} and lead.residual_fields == ["lead"]


def test_scope_sites_without_a_site_filter_and_defensive_cases():
    assert body(rq(), scope("sites", [A, B])) == {"siteIds": [A, B]}
    # a site filter outside the scope can't happen; the scope is never exceeded
    outside = push(rq(filters=[rf("site", "in", "elsewhere")]), scope("sites", [A, B]))
    assert outside.filter.siteIds == [A, B] and outside.residual_fields == ["site"]
    # two disjoint site filters: keep the first, the second is client-side
    disjoint = push(rq(filters=[rf("site", "in", A), rf("site", "in", B)]))
    assert disjoint.filter.siteIds == [A] and disjoint.pushed_fields == [] and disjoint.residual_fields == ["site"]
    # two overlapping site filters intersect
    assert body(rq(filters=[rf("site", "in", A, B), rf("site", "in", B, C)])) == {"siteIds": [B]}


def test_scope_own_with_an_assignee_filter():
    me = push(rq(filters=[rf("assignee", "in", "u1")]), scope("own", user_id="u1"))
    assert me.filter.assigneeEmployeeId == "u1" and me.pushed_fields == ["assignee"] and me.assignee_ids == []
    other = push(rq(filters=[rf("assignee", "in", "u2")]), scope("own", user_id="u1"))  # cannot happen (P04)
    assert other.filter.assigneeEmployeeId == "u1" and other.residual_fields == ["assignee"]


def test_everything_else_is_client_side():
    q = rq(filters=[rf("is_draft", "is_false", origin="default"), rf("is_due_soon", "is_true"), rf("is_late_start", "is_true"),
                    rf("days_overdue", "gt", "3"), rf("lead", "in", "e1"), rf("assignment_type", "in", "TEAM"),
                    rf("is_stale", "is_true"), rf("completed_late", "is_true"), rf("has_subtasks", "is_true"),
                    rf("progress_pct", "lt", "50"), rf("idle_days", "gt", "7")], window=window())
    result = push(q)
    assert result.filter.to_body() == {} and result.pushed_fields == []
    assert result.residual_fields == ["is_draft", "is_due_soon", "is_late_start", "days_overdue", "lead", "assignment_type",
                                      "is_stale", "completed_late", "has_subtasks", "progress_pct", "idle_days"]


def test_completion_questions():
    window_only = rq(metrics=["task_count"], window=window("completed_date"))
    assert is_completion_question(window_only) and body(window_only) == {"status": "COMPLETED"}
    for metric in ("completed_count", "completed_late_count", "on_time_rate"):
        assert body(rq(metrics=[metric])) == {"status": "COMPLETED"}
    assert not is_completion_question(rq(metrics=["task_count"], window=window("due_date")))
    # an explicit status constraint of its own wins; an overdue question is not "completed only"
    own_status = rq(metrics=["completed_count"], filters=[rf("status_category", "in", "open")])
    assert body(own_status) == {"excludeStatuses": ["COMPLETED"]} and not completed_only(own_status)
    overdue = rq(metrics=["completed_late_count"], filters=[rf("is_overdue", "is_true")])
    assert body(overdue) == {"status": "OVER_DUE"} and not completed_only(overdue)
    # scope and other filters combine with it
    combined = body(rq(metrics=["completed_count"], filters=[rf("site", "in", A)]), scope("own", user_id="u9"))
    assert combined == {"assigneeEmployeeId": "u9", "siteIds": [A], "status": "COMPLETED"}


def test_subtask_queries_push_only_rules_1_2_3_8():
    q = rq(subject="subtask", topic="overdue_stale", shape="list",
           filters=[rf("site", "in", A), rf("priority", "in", "HIGH"), rf("title", "contains", "x"),
                    rf("assignee", "in", "e1"), rf("is_overdue", "is_true"), rf("subtask_status", "in", "DONE"),
                    rf("status_category", "in", "open")])
    result = push(q, scope("sites", [A, B]))
    # the title is the SUBTASK's title: it must not filter the parent tasks (decision 2026-10-03)
    assert result.filter.to_body() == {"priority": "HIGH", "siteIds": [A]}
    assert result.pushed_fields == ["site", "priority"]
    assert result.residual_fields == ["title", "assignee", "is_overdue", "subtask_status", "status_category"]
    assert result.assignee_ids == []
    # the own-tasks scope still applies to the parents; the completion rule does not
    own = rq(subject="subtask", metrics=["completed_count"])
    assert body(own, scope("own", user_id="u2")) == {"assigneeEmployeeId": "u2"}


def test_pushdown_is_deterministic_and_does_not_change_the_query():
    q = rq(filters=[rf("site", "in", A, B), rf("status_category", "in", "open"), rf("priority", "in", "URGENT")])
    before = q.model_dump()
    first, second = push(q), push(q)
    assert first == second and q.model_dump() == before
    assert first.pushed_fields == ["site", "status_category", "priority"]  # in the order the filters appear
