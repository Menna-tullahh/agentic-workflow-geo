from __future__ import annotations

import pytest

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.models.request import (
    AnalyticsQuery,
    AnalyticsRequest,
    Filter,
    Sort,
    TimeWindow,
    UnderstandContext,
)
from app.modules.tasks_analyzer.semantic.roles import scope_for
from app.modules.tasks_analyzer.understanding.validator import coerce_and_validate

CTX = UnderstandContext(now=FIXTURE_NOW, timezone="Africa/Cairo", locale="en-US",
                        role_scope=scope_for("EMPLOYER"), week_start="sunday")


def flt(field: str, op: str, *values: str) -> Filter:
    return Filter(field=field, op=op, values=list(values))


def tw(preset: str, on: str = "due_date", n_days=None, from_date=None, to_date=None) -> TimeWindow:
    return TimeWindow(on=on, preset=preset, n_days=n_days, from_date=from_date, to_date=to_date)


def query(**overrides) -> AnalyticsQuery:
    base = dict(topic="overdue_stale", shape="list", subject="task", metrics=[], filters=[], time_window=None,
                group_by=[], sort=None, limit=None, target_task=None, stale_after_days=None, yes_no=False)
    base.update(overrides)
    return AnalyticsQuery(**base)


def request(*queries: AnalyticsQuery, **overrides) -> AnalyticsRequest:
    base = dict(queries=list(queries), is_follow_up=False, needs_clarification=False, clarification_question=None,
                out_of_scope=False, out_of_scope_reason=None, confidence=0.9)
    base.update(overrides)
    return AnalyticsRequest(**base)


def check(req: AnalyticsRequest):
    return coerce_and_validate(req, CTX)


def codes(req: AnalyticsRequest) -> list[str]:
    return [i.code for i in check(req)[1]]


def first_filter(req: AnalyticsRequest) -> Filter:
    return check(req)[0].queries[0].filters[0]


# ------------------------------------------------------------------ coercions


def test_coercions():
    # enum synonyms → codes
    assert first_filter(request(query(filters=[flt("status", "in", "in progress")]))).values == ["IN_PROGRESS"]
    # numbers: Arabic digits, units and % are stripped
    assert first_filter(request(query(filters=[flt("days_overdue", "gt", "٣")]))).values == ["3"]
    # is_true / is_false: values dropped
    assert first_filter(request(query(filters=[flt("is_overdue", "is_true", "yes")]))).values == []
    # "me" → @me
    assert first_filter(request(query(filters=[flt("assignee", "in", "me")]))).values == ["@me"]
    # limit clamped to 1-50
    assert check(request(query(limit=200)))[0].queries[0].limit == 50
    # Code never strips Arabic prepositions (user decision, 2026-10-03): the LLM decides, so a value that
    # reaches the validator is kept exactly as it is
    assert first_filter(request(query(filters=[flt("assignee", "in", "لأحمد")]))).values == ["لأحمد"]
    assert first_filter(request(query(filters=[flt("assignee", "in", "وليد")]))).values == ["وليد"]
    assert first_filter(request(query(filters=[flt("site", "in", "بالمعادي")]))).values == ["بالمعادي"]


def test_more_coercions():
    def values(f: Filter) -> list[str]:
        return first_filter(request(query(filters=[f]))).values

    assert values(flt("status_category", "in", "In Review")) == ["in_review"]  # categories stay lowercase
    assert values(flt("status_category", "in", "OPEN")) == ["open"]
    assert values(flt("priority", "in", "urgent")) == ["URGENT"]
    assert values(flt("priority", "in", "ASAP")) == ["URGENT"]
    assert values(flt("status", "in", "معلقة")) == ["ON_HOLD"]
    assert values(flt("status", "in", "in_progress")) == ["IN_PROGRESS"]
    assert values(flt("days_in_status", "gt", "5 days")) == ["5"]
    assert values(flt("days_in_status", "gt", "٥ أيام")) == ["5"]
    assert values(flt("progress_pct", "lt", "50%")) == ["50"]
    assert values(flt("progress_pct", "lt", "2.50")) == ["2.5"]
    assert values(flt("days_overdue", "gt", "abc")) == ["abc"]  # not fixable: stays, becomes an issue
    for me in ("I", "myself", "أنا", "انا", "@ME", " Me "):
        assert values(flt("lead", "in", me)) == ["@me"]
    assert values(flt("assignee", "in", "Sara", "me")) == ["Sara", "@me"]
    assert values(flt("site", "in", "me")) == ["me"]  # only assignee / lead understand "me"


def test_coercion_notes_dedupe_and_clamps():
    q = query(
        filters=[flt("status", "in", "in progress"), flt("status", "in", "IN_PROGRESS"), flt("is_overdue", "is_true", "x")],
        limit=0, stale_after_days=1000, time_window=tw("next_n_days", n_days=0),
    )
    coerced, issues, notes = check(request(q, confidence=1.7))
    result = coerced.queries[0]
    assert [f.field for f in result.filters] == ["status", "is_overdue"]  # identical filters deduplicated
    assert (result.limit, result.stale_after_days, result.time_window.n_days) == (1, 365, 1)
    assert coerced.confidence == 1.0
    assert issues == []
    assert any("duplicate" in n for n in notes) and any("limit" in n for n in notes)
    assert check(request(query(), confidence=-0.5))[0].confidence == 0.0


def test_summary_is_cleared_and_input_is_not_mutated():
    summary = query(shape="summary", topic="status_progress", metrics=["task_count"], group_by=["status"],
                    sort=Sort(by="task_count", direction="desc"), limit=3)
    original = request(summary)
    before = original.model_dump()
    coerced = check(original)[0].queries[0]
    assert (coerced.metrics, coerced.group_by, coerced.sort, coerced.limit) == ([], [], None, None)
    assert original.model_dump() == before


# ------------------------------------------------------------------ validation codes (one test each)


def test_code_queries_count():
    assert "queries_count" in codes(request())  # analytics with no query
    assert "queries_count" in codes(request(*[query() for _ in range(4)]))
    assert "queries_count" not in codes(request(*[query() for _ in range(3)]))
    assert codes(request(out_of_scope=True, out_of_scope_reason="not_tasks")) == []
    assert codes(request(needs_clarification=True, clarification_question="Which task?")) == []


def test_code_unknown_value():
    assert "unknown_value" in codes(request(query(filters=[flt("status", "in", "BOGUS")])))
    assert "unknown_value" in codes(request(query(filters=[flt("priority", "in", "EXTREME")])))
    assert "unknown_value" in codes(request(query(filters=[flt("status_category", "in", "finished")])))
    assert "unknown_value" not in codes(request(query(filters=[flt("status", "in", "ON_HOLD")])))


def test_code_op_not_allowed_for_field():
    assert "op_not_allowed_for_field" in codes(request(query(filters=[flt("status", "eq", "ON_HOLD")])))
    assert "op_not_allowed_for_field" in codes(request(query(filters=[flt("priority", "gt", "HIGH")])))
    assert "op_not_allowed_for_field" in codes(request(query(filters=[flt("is_overdue", "in", "x")])))
    assert "op_not_allowed_for_field" in codes(request(query(filters=[flt("days_overdue", "in", "3")])))
    assert "op_not_allowed_for_field" not in codes(request(query(filters=[flt("days_overdue", "gte", "3")])))


def test_code_values_count():
    assert "values_count" in codes(request(query(filters=[flt("status", "in")])))
    assert "values_count" in codes(request(query(filters=[flt("status", "not_in")])))
    assert "values_count" in codes(request(query(filters=[flt("title", "contains", "a", "b")])))
    assert "values_count" in codes(request(query(filters=[flt("days_overdue", "gt", "1", "2")])))
    assert "values_count" in codes(request(query(filters=[flt("days_overdue", "between", "3")])))
    assert "values_count" not in codes(request(query(filters=[flt("days_overdue", "between", "3", "7")])))
    assert "values_count" not in codes(request(query(filters=[flt("status", "in", "ON_HOLD", "COMPLETED")])))
    assert "values_count" not in codes(request(query(filters=[flt("is_overdue", "is_true", "ignored")])))


def test_code_not_a_number():
    assert "not_a_number" in codes(request(query(filters=[flt("days_overdue", "gt", "abc")])))
    assert "not_a_number" in codes(request(query(filters=[flt("progress_pct", "between", "10", "lots")])))
    assert "not_a_number" not in codes(request(query(filters=[flt("days_overdue", "gt", "3 days")])))


def test_code_at_me_not_allowed():
    assert "at_me_not_allowed" in codes(request(query(filters=[flt("site", "in", "@me")])))
    assert "at_me_not_allowed" in codes(request(query(filters=[flt("title", "contains", "@me")])))
    assert "at_me_not_allowed" not in codes(request(query(filters=[flt("assignee", "in", "@me")])))
    assert "at_me_not_allowed" not in codes(request(query(filters=[flt("lead", "in", "@me")])))


def test_code_subject_field_mismatch():
    assert "subject_field_mismatch" in codes(request(query(subject="subtask", filters=[flt("status", "in", "ON_HOLD")])))
    assert "subject_field_mismatch" in codes(request(query(subject="subtask", filters=[flt("is_stale", "is_true")])))
    assert "subject_field_mismatch" in codes(request(query(subject="task", filters=[flt("subtask_status", "in", "DONE")])))
    ok = request(query(subject="subtask", filters=[flt("is_overdue", "is_true"), flt("subtask_status", "in", "DONE"),
                                                   flt("assignee", "in", "Sara"), flt("title", "contains", "x"),
                                                   flt("site", "in", "Maadi"), flt("priority", "in", "HIGH"),
                                                   flt("days_overdue", "gt", "1")]))
    assert "subject_field_mismatch" not in codes(ok)


def test_code_subject_metric_mismatch():
    assert "subject_metric_mismatch" in codes(request(query(subject="subtask", metrics=["completion_rate"])))
    assert "subject_metric_mismatch" not in codes(
        request(query(subject="subtask", metrics=["task_count", "share_pct", "overdue_count"])))
    assert "subject_metric_mismatch" not in codes(request(query(subject="task", metrics=["completion_rate"])))


def test_code_subject_dimension_mismatch():
    assert "subject_dimension_mismatch" in codes(request(query(subject="subtask", shape="breakdown", group_by=["priority"])))
    assert "subject_dimension_mismatch" in codes(request(query(subject="task", shape="breakdown", group_by=["parent_task"])))
    assert "subject_dimension_mismatch" in codes(request(query(subject="task", shape="breakdown", group_by=["subtask_status"])))
    assert "subject_dimension_mismatch" not in codes(
        request(query(subject="subtask", shape="breakdown", group_by=["subtask_status", "assignee"])))
    assert "subject_dimension_mismatch" not in codes(request(query(shape="breakdown", group_by=["assignee"])))


def test_code_time_window_incomplete():
    assert "time_window_incomplete" in codes(request(query(time_window=tw("next_n_days"))))
    assert "time_window_incomplete" in codes(request(query(time_window=tw("last_n_days"))))
    assert "time_window_incomplete" in codes(request(query(time_window=tw("custom"))))
    assert "time_window_incomplete" not in codes(request(query(time_window=tw("next_n_days", n_days=2))))
    assert "time_window_incomplete" not in codes(request(query(time_window=tw("custom", from_date="2026-09-01"))))
    assert "time_window_incomplete" not in codes(request(query(time_window=tw("this_week", on="scheduled"))))


def test_code_bad_date():
    assert "bad_date" in codes(request(query(time_window=tw("custom", from_date="03/10/2026"))))
    assert "bad_date" in codes(request(query(time_window=tw("custom", from_date="2026-09-01", to_date="2026-13-40"))))
    assert "bad_date" in codes(request(query(time_window=tw("custom", to_date="tomorrow"))))
    assert "bad_date" not in codes(request(query(time_window=tw("custom", from_date="2026-09-01", to_date="2026-09-30"))))


def test_code_group_by_too_many_and_duplicate():
    assert "group_by_too_many" in codes(request(query(shape="breakdown", group_by=["site", "status", "priority"])))
    assert "group_by_too_many" not in codes(request(query(shape="breakdown", group_by=["site", "status"])))
    assert "group_by_duplicate" in codes(request(query(shape="breakdown", group_by=["site", "site"])))
    assert "group_by_duplicate" not in codes(request(query(shape="breakdown", group_by=["site", "status"])))


def test_code_sort_by_unknown():
    breakdown = dict(shape="breakdown", metrics=["task_count"], group_by=["site"])
    assert "sort_by_unknown" in codes(request(query(**breakdown, sort=Sort(by="completion_rate", direction="desc"))))
    assert "sort_by_unknown" not in codes(request(query(**breakdown, sort=Sort(by="task_count", direction="desc"))))
    assert "sort_by_unknown" not in codes(request(query(shape="breakdown", metrics=[], group_by=["site"],
                                                        sort=Sort(by="task_count", direction="desc"))))
    assert "sort_by_unknown" in codes(request(query(shape="list", sort=Sort(by="bogus", direction="asc"))))
    assert "sort_by_unknown" in codes(request(query(shape="list", sort=Sort(by="task_count", direction="asc"))))
    for field in ("due_at", "days_overdue", "idle_days", "title", "priority", "completed_at"):
        assert "sort_by_unknown" not in codes(request(query(shape="list", sort=Sort(by=field, direction="asc"))))


def test_code_detail_needs_target_is_not_repairable():
    issues = check(request(query(shape="detail", topic="status_progress")))[1]
    assert [(i.code, i.repairable) for i in issues] == [("detail_needs_target", False)]
    assert check(request(query(shape="detail", target_task="   ")))[1][0].code == "detail_needs_target"
    assert codes(request(query(shape="detail", target_task="HVAC calibration"))) == []


def test_all_other_codes_are_repairable_and_have_paths():
    bad = request(query(filters=[flt("status", "eq", "BOGUS"), flt("site", "in", "@me")], group_by=["site", "site"]))
    issues = check(bad)[1]
    assert issues and all(i.repairable for i in issues)
    assert all(i.path.startswith("queries[0]") and i.message for i in issues)
    assert {"queries[0].filters[0].op", "queries[0].filters[1].values"} <= {i.path for i in issues}


def test_a_clean_request_has_no_issues():
    ok = request(query(filters=[flt("is_overdue", "is_true"), flt("priority", "in", "URGENT")],
                       sort=Sort(by="days_overdue", direction="desc"), limit=5))
    coerced, issues, notes = check(ok)
    assert issues == [] and notes == [] and coerced == ok


@pytest.mark.parametrize("language_filter", ["status", "priority", "status_category", "assignment_type", "subtask_status"])
def test_enum_fields_all_have_a_synonym_kind(language_filter):
    # a bogus value is reported (not a crash) for every enum field
    subject = "subtask" if language_filter == "subtask_status" else "task"
    assert "unknown_value" in codes(request(query(subject=subject, filters=[flt(language_filter, "in", "zzz")])))
