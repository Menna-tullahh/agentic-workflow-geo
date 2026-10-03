from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.compute.derive import DeriveContext, derive, derive_all, derive_subtask
from app.modules.tasks_analyzer.compute.filters import (
    ENRICHMENT_FIELDS,
    apply_filters,
    apply_window,
    in_subtask_window,
    matches,
    matches_subtask,
)
from app.modules.tasks_analyzer.models.facts import PersonRef, SubtaskFact, TaskFact
from app.modules.tasks_analyzer.models.resolved import ResolvedFilter, ResolvedWindow
from app.modules.tasks_analyzer.semantic.definitions import Thresholds
from app.modules.tasks_analyzer.semantic.time_windows import resolve_period

CAIRO = ZoneInfo("Africa/Cairo")
NOW = FIXTURE_NOW
CTX = DeriveContext(now=NOW, tz=CAIRO, thresholds=Thresholds(), stale_after_days=14)


def local(*args: int) -> datetime:
    return datetime(*args, tzinfo=CAIRO).astimezone(timezone.utc)


def tf(**overrides) -> TaskFact:
    base = dict(id="t1", title="Fix the HVAC", status="IN_PROGRESS", priority="HIGH", is_overdue=False, is_draft=False,
                start_at=NOW - timedelta(days=10), due_at=NOW + timedelta(days=5), assignees=(), lead_id=None)
    base.update(overrides)
    return TaskFact(**base)


def dt(**overrides):
    return derive(tf(**overrides), CTX)


def rf(field: str, op: str, *values: str) -> ResolvedFilter:
    return ResolvedFilter(field=field, op=op, values=list(values), labels=list(values), origin="llm")


def window(on: str, preset: str = "this_week") -> ResolvedWindow:
    period = resolve_period(preset, now=NOW, tz=CAIRO, week_start="sunday")
    return ResolvedWindow(on=on, preset=preset, start=period.start, end=period.end, label_en="", label_ar="")


def ids(items) -> list[str]:
    return [d.fact.id for d in items]


def test_filter_all_reapplied():
    items = [dt(id="a", priority="URGENT"), dt(id="b", priority="LOW"), dt(id="c", priority="URGENT")]
    # the server filtered by priority, but a stray row came back: it is removed here
    assert ids(apply_filters(items, [rf("priority", "in", "URGENT")])) == ["a", "c"]
    assert ids(apply_filters(items, [rf("priority", "in", "URGENT"), rf("title", "contains", "hvac")])) == ["a", "c"]


def test_filter_site_skip_untagged():
    items = [dt(id="untagged"), dt(id="here", site_id="s1"), dt(id="elsewhere", site_id="s2")]
    kept = apply_filters(items, [rf("site", "in", "s1")])
    assert ids(kept) == ["untagged", "here"]  # an untagged row came from a siteIds-filtered call: kept
    assert ids(apply_filters(items, [rf("site", "in", "s1", "s2")])) == ["untagged", "here", "elsewhere"]


def test_filter_assignee_any():
    team = dt(id="team", assignees=(PersonRef("a", "A"), PersonRef("b", "B"), PersonRef("c", "C")))
    solo = dt(id="solo", assignees=(PersonRef("z", "Z"),))
    nobody = dt(id="nobody")
    items = [team, solo, nobody]
    assert ids(apply_filters(items, [rf("assignee", "in", "b")])) == ["team"]  # any of its assignees
    assert ids(apply_filters(items, [rf("assignee", "in", "c", "z")])) == ["team", "solo"]
    assert ids(apply_filters(items, [rf("assignee", "in", "nobody-here")])) == []


def test_window_scheduled_overlap():
    this_week = window("scheduled")  # Sun 27 Sep – Sun 4 Oct, local
    thu_to_mon = dt(id="in", start_at=local(2026, 9, 24, 9), due_at=local(2026, 9, 28, 17))
    ended_last_saturday = dt(id="out", start_at=local(2026, 9, 20, 9), due_at=local(2026, 9, 26, 23, 59))
    assert ids(apply_window([thu_to_mon, ended_last_saturday], this_week)) == ["in"]
    ends_sunday_morning = dt(id="edge", start_at=local(2026, 9, 20, 9), due_at=local(2026, 9, 27, 0, 0))
    assert ids(apply_window([ends_sunday_morning], this_week)) == ["edge"]  # due exactly at the start of the week


# ---- extras (not in the P07 test table) ----


def test_enum_and_category_filters():
    items = [dt(id="a", status="ON_HOLD"), dt(id="b", status="COMPLETED"), dt(id="c", status="PENDING_APPROVAL"),
             dt(id="d", status="NOT_STARTED")]
    assert ids(apply_filters(items, [rf("status", "in", "ON_HOLD", "COMPLETED")])) == ["a", "b"]
    assert ids(apply_filters(items, [rf("status", "not_in", "COMPLETED")])) == ["a", "c", "d"]
    assert ids(apply_filters(items, [rf("status_category", "in", "open")])) == ["a", "c", "d"]  # everything but COMPLETED
    assert ids(apply_filters(items, [rf("status_category", "in", "in_review")])) == ["c"]
    assert ids(apply_filters(items, [rf("status_category", "in", "paused", "done")])) == ["a", "b"]
    assert ids(apply_filters(items, [rf("status_category", "not_in", "open")])) == ["b"]
    no_priority = dt(priority=None)
    assert matches(no_priority, rf("priority", "in", "HIGH")) is False and matches(no_priority, rf("priority", "not_in", "HIGH"))
    assert ids(apply_filters([dt(id="x", assignment_type="TEAM"), dt(id="y")], [rf("assignment_type", "in", "TEAM")])) == ["x"]


def test_lead_title_and_text():
    items = [dt(id="a", lead_id="L1", title="Fix the HVAC"), dt(id="b", lead_id="L2", title="Paint walls"),
             dt(id="c", lead_id=None, title="مراجعة التكييف")]
    assert ids(apply_filters(items, [rf("lead", "in", "L1", "L2")])) == ["a", "b"]
    assert ids(apply_filters(items, [rf("title", "contains", "hVaC")])) == ["a"]  # casefolded substring
    assert ids(apply_filters(items, [rf("title", "contains", "التكييف")])) == ["c"]
    assert ids(apply_filters(items, [rf("title", "contains", "")])) == ["a", "b", "c"]


def test_number_filters():
    items = [dt(id="late3", is_overdue=True, due_at=NOW - timedelta(days=3)), dt(id="late8", is_overdue=True, due_at=NOW - timedelta(days=8)),
             dt(id="ontime")]
    assert ids(apply_filters(items, [rf("days_overdue", "gt", "3")])) == ["late8"]
    assert ids(apply_filters(items, [rf("days_overdue", "gte", "3")])) == ["late3", "late8"]
    assert ids(apply_filters(items, [rf("days_overdue", "lt", "8")])) == ["late3"]
    assert ids(apply_filters(items, [rf("days_overdue", "lte", "8")])) == ["late3", "late8"]
    assert ids(apply_filters(items, [rf("days_overdue", "eq", "8")])) == ["late8"]
    assert ids(apply_filters(items, [rf("days_overdue", "between", "3", "8")])) == ["late3", "late8"]  # inclusive
    assert ids(apply_filters(items, [rf("days_overdue", "between", "4", "7")])) == []
    assert matches(items[2], rf("days_overdue", "lt", "100")) is False  # an unknown number never matches
    assert ids(apply_filters(items, [rf("due_in_days", "gt", "0")])) == ["ontime"]
    assert matches(items[0], rf("days_overdue", "gt", "abc")) is False  # not a number: no match, no crash
    assert matches(items[0], rf("days_overdue", "gt")) is False
    progress = [dt(id="half", subtasks_done=1, subtasks_total=2), dt(id="none")]
    assert ids(apply_filters(progress, [rf("progress_pct", "lt", "50.5")])) == ["half"]
    assert ids(apply_filters(progress, [rf("progress_pct", "lt", "100")])) == ["half"]  # unknown progress: no match


def test_bool_filters():
    items = [dt(id="draft", is_draft=True), dt(id="over", is_overdue=True, due_at=NOW - timedelta(days=1)),
             dt(id="subs", subtasks_total=2), dt(id="plain")]
    assert ids(apply_filters(items, [rf("is_draft", "is_true")])) == ["draft"]
    assert ids(apply_filters(items, [rf("is_draft", "is_false")])) == ["over", "subs", "plain"]
    assert ids(apply_filters(items, [rf("is_overdue", "is_true")])) == ["over"]
    assert ids(apply_filters(items, [rf("has_subtasks", "is_true")])) == ["subs"]
    due_soon = dt(id="soon", due_at=NOW + timedelta(hours=10))
    assert matches(due_soon, rf("is_due_soon", "is_true")) and not matches(dt(), rf("is_due_soon", "is_true"))
    late = dt(id="ls", status="NOT_STARTED", start_at=NOW - timedelta(hours=2))
    assert matches(late, rf("is_late_start", "is_true"))


def test_enrichment_fields_never_match_until_enriched():
    plain = dt(id="plain")
    enriched = dt(id="stale", enriched=True, last_activity_at=NOW - timedelta(days=30), status_since=NOW - timedelta(days=30))
    items = [plain, enriched]
    assert ids(apply_filters(items, [rf("is_stale", "is_true")])) == ["stale"]
    assert ids(apply_filters(items, [rf("idle_days", "gt", "10")])) == ["stale"]
    assert ids(apply_filters(items, [rf("days_in_status", "gte", "30")])) == ["stale"]
    assert ENRICHMENT_FIELDS == {"is_stale", "idle_days", "days_in_status", "completed_late"}
    # skip: those filters are left out (the first pass, before enrichment)
    assert ids(apply_filters(items, [rf("is_stale", "is_true"), rf("priority", "in", "HIGH")], skip=ENRICHMENT_FIELDS)) == ["plain", "stale"]
    on_time = dt(id="done", status="COMPLETED", due_at=NOW - timedelta(days=5), completed_at=NOW - timedelta(days=6))
    late = dt(id="late", status="COMPLETED", due_at=NOW - timedelta(days=5), completed_at=NOW - timedelta(days=1))
    assert matches(on_time, rf("completed_late", "is_false")) and not matches(on_time, rf("completed_late", "is_true"))
    assert matches(late, rf("completed_late", "is_true")) and not matches(late, rf("completed_late", "is_false"))


def test_unknown_fields_do_not_restrict():
    item = dt()
    assert matches(item, rf("subtask_status", "in", "DONE")) is True  # a subtask field says nothing about a task
    assert apply_filters([item], []) == [item]
    assert apply_filters([], [rf("priority", "in", "HIGH")]) == []


def test_every_filter_must_match():
    items = [dt(id="a", priority="HIGH", status="ON_HOLD"), dt(id="b", priority="HIGH", status="COMPLETED"),
             dt(id="c", priority="LOW", status="ON_HOLD")]
    both = [rf("priority", "in", "HIGH"), rf("status", "in", "ON_HOLD")]
    assert ids(apply_filters(items, both)) == ["a"]


def test_windows_by_anchor():
    week = lambda on: window(on)
    inside, before, after = local(2026, 9, 30, 12), local(2026, 9, 20, 12), local(2026, 10, 10, 12)
    items = [dt(id="in", start_at=inside, due_at=inside + timedelta(hours=1), completed_at=inside, last_activity_at=inside),
             dt(id="before", start_at=before, due_at=before, completed_at=before, last_activity_at=before),
             dt(id="after", start_at=after, due_at=after, completed_at=after, last_activity_at=after),
             dt(id="none", start_at=None, due_at=None, completed_at=None, last_activity_at=None)]
    assert ids(apply_window(items, week("due_date"))) == ["in"]
    assert ids(apply_window(items, week("start_date"))) == ["in"]
    assert ids(apply_window(items, week("completed_date"))) == ["in"]
    assert ids(apply_window(items, week("last_activity"))) == ["in"]
    assert ids(apply_window(items, week("scheduled"))) == ["in"]
    assert ids(apply_window(items, None)) == ["in", "before", "after", "none"]
    # the activity-based anchors wait until after enrichment
    assert ids(apply_window(items, week("completed_date"), skip_enrichment_anchors=True)) == ["in", "before", "after", "none"]
    assert ids(apply_window(items, week("last_activity"), skip_enrichment_anchors=True)) == ["in", "before", "after", "none"]
    assert ids(apply_window(items, week("due_date"), skip_enrichment_anchors=True)) == ["in"]  # the others still apply
    open_start = ResolvedWindow(on="due_date", preset="before_today", start=None, end=local(2026, 10, 1), label_en="", label_ar="")
    assert ids(apply_window(items, open_start)) == ["in", "before"]
    assert ids(apply_window(items, window("scheduled"))) == ["in"]  # a missing start uses the due date, both missing: no


def test_scheduled_uses_the_other_date_when_one_is_missing():
    only_due = dt(id="due", start_at=None, due_at=local(2026, 9, 29, 10))
    only_start = dt(id="start", start_at=local(2026, 9, 29, 10), due_at=None)
    neither = dt(id="neither", start_at=None, due_at=None)
    assert ids(apply_window([only_due, only_start, neither], window("scheduled"))) == ["due", "start"]


def test_subtask_filters():
    parent = dict(parent_id="p", parent_title="Parent")
    items = [derive_subtask(SubtaskFact(id="s1", title="Wire the pump", status="IN_PROGRESS", due_at=NOW - timedelta(days=3),
                                        assignee=PersonRef("a1", "Ann"), site_id="site1", parent_priority="HIGH", **parent), CTX),
             derive_subtask(SubtaskFact(id="s2", title="Paint", status="DONE", due_at=NOW - timedelta(days=3), assignee=None,
                                        site_id=None, parent_priority=None, **parent), CTX)]
    first, second = items
    assert matches_subtask(first, rf("subtask_status", "in", "IN_PROGRESS")) and not matches_subtask(second, rf("subtask_status", "in", "IN_PROGRESS"))
    assert matches_subtask(first, rf("is_overdue", "is_true")) and not matches_subtask(second, rf("is_overdue", "is_true"))
    assert matches_subtask(first, rf("days_overdue", "gt", "2")) and not matches_subtask(second, rf("days_overdue", "gt", "2"))
    assert matches_subtask(first, rf("assignee", "in", "a1")) and not matches_subtask(second, rf("assignee", "in", "a1"))
    assert matches_subtask(first, rf("title", "contains", "PUMP")) and not matches_subtask(second, rf("title", "contains", "pump"))
    assert matches_subtask(first, rf("priority", "in", "HIGH")) and not matches_subtask(second, rf("priority", "in", "HIGH"))
    assert matches_subtask(second, rf("site", "in", "other")) is True  # untagged: kept
    assert not matches_subtask(first, rf("site", "in", "other"))
    assert matches_subtask(first, rf("status_category", "in", "open")) is True  # a parent-level default does not apply to subtasks
    assert in_subtask_window(first, window("due_date", "this_week")) is True  # due 30 Sep: inside 27 Sep – 4 Oct
    assert in_subtask_window(first, window("due_date", "last_week")) is False
    assert in_subtask_window(first, window("due_date", "next_week")) is False
