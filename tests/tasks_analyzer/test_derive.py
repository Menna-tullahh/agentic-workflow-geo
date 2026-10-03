from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.compute.derive import DeriveContext, derive, derive_all, derive_subtask
from app.modules.tasks_analyzer.compute.filters import matches
from app.modules.tasks_analyzer.models.facts import PersonRef, SubtaskFact, TaskFact
from app.modules.tasks_analyzer.models.resolved import ResolvedFilter
from app.modules.tasks_analyzer.semantic.definitions import Thresholds

CAIRO = ZoneInfo("Africa/Cairo")
NOW = FIXTURE_NOW
CTX = DeriveContext(now=NOW, tz=CAIRO, thresholds=Thresholds(), stale_after_days=14)


def tf(**overrides) -> TaskFact:
    base = dict(id="t1", title="Task", status="IN_PROGRESS", priority="HIGH", is_overdue=False, is_draft=False,
                start_at=NOW - timedelta(days=10), due_at=NOW + timedelta(days=5), assignees=(), lead_id=None)
    base.update(overrides)
    return TaskFact(**base)


def sf(**overrides) -> SubtaskFact:
    base = dict(id="s1", parent_id="t1", parent_title="Parent", title="Sub", status="IN_PROGRESS",
                due_at=NOW + timedelta(days=1), assignee=None)
    base.update(overrides)
    return SubtaskFact(**base)


def rf(field: str, op: str, *values: str) -> ResolvedFilter:
    return ResolvedFilter(field=field, op=op, values=list(values), labels=list(values), origin="llm")


def test_derive_overdue_days():
    d = derive(tf(is_overdue=True, due_at=NOW - timedelta(days=3)), CTX)
    assert d.days_overdue == 3 and d.overdue_bucket == "2-3d" and d.due_in_days == -3


def test_derive_not_enriched_stale_unknown():
    d = derive(tf(), CTX)
    assert d.is_stale is None and d.stale_reason is None and d.idle_days is None and d.days_in_status is None
    assert matches(d, rf("is_stale", "is_true")) is False and matches(d, rf("is_stale", "is_false")) is False  # unknown: never


# ---- extras (not in the P07 test table) ----


def test_overdue_days_only_when_the_api_flag_is_set():
    past_due_but_not_flagged = derive(tf(is_overdue=False, due_at=NOW - timedelta(days=9)), CTX)  # e.g. pending approval
    assert past_due_but_not_flagged.days_overdue is None and past_due_but_not_flagged.overdue_bucket is None
    assert past_due_but_not_flagged.due_in_days == -9
    flagged_today = derive(tf(is_overdue=True, due_at=NOW - timedelta(hours=2)), CTX)  # due earlier today: day 0
    assert flagged_today.days_overdue == 0 and flagged_today.overdue_bucket == "0-1d"
    assert derive(tf(is_overdue=True, due_at=None), CTX).days_overdue is None
    assert derive(tf(is_overdue=True, due_at=NOW - timedelta(days=30)), CTX).overdue_bucket == ">7d"


def test_category_open_progress_and_dates():
    done = derive(tf(status="COMPLETED"), CTX)
    assert (done.category, done.is_open, done.progress_pct) == ("done", False, 100.0)
    review = derive(tf(status="PENDING_VERIFICATION", subtasks_done=1, subtasks_total=4), CTX)
    assert (review.category, review.is_open, review.progress_pct) == ("in_review", True, 25.0)
    assert derive(tf(status="MYSTERY"), CTX).category == "unknown"  # never an exception
    assert derive(tf(due_at=datetime(2026, 10, 2, 22, 30, tzinfo=timezone.utc)), CTX).due_date_local == "2026-10-03"  # Cairo date
    assert derive(tf(due_at=None), CTX).due_date_local is None and derive(tf(due_at=None), CTX).due_in_days is None
    assert derive(tf(checklist_done=3, checklist_total=4), CTX).progress_pct == 75.0


def test_due_soon_and_late_start():
    assert derive(tf(due_at=NOW + timedelta(hours=47)), CTX).is_due_soon is True
    assert derive(tf(due_at=NOW + timedelta(hours=49)), CTX).is_due_soon is False
    wide = DeriveContext(now=NOW, tz=CAIRO, thresholds=Thresholds(due_soon_hours=100), stale_after_days=14)
    assert derive(tf(due_at=NOW + timedelta(hours=99)), wide).is_due_soon is True
    assert derive(tf(status="NOT_STARTED", start_at=NOW - timedelta(hours=1)), CTX).is_late_start is True
    assert derive(tf(status="IN_PROGRESS", start_at=NOW - timedelta(hours=1)), CTX).is_late_start is False


def test_enriched_task_gets_idle_days_and_stale_state():
    fresh = derive(tf(enriched=True, last_activity_at=NOW - timedelta(days=2), status_since=NOW - timedelta(days=3)), CTX)
    assert (fresh.idle_days, fresh.days_in_status, fresh.is_stale, fresh.stale_reason) == (2, 3, False, None)
    idle = derive(tf(enriched=True, last_activity_at=NOW - timedelta(days=20), status_since=NOW - timedelta(days=3)), CTX)
    assert (idle.is_stale, idle.stale_reason) == (True, "no_activity")
    stuck = derive(tf(enriched=True, last_activity_at=NOW - timedelta(days=1), status_since=NOW - timedelta(days=30)), CTX)
    assert (stuck.is_stale, stuck.stale_reason) == (True, "stuck_in_status")
    both = derive(tf(enriched=True, last_activity_at=NOW - timedelta(days=20), status_since=NOW - timedelta(days=30)), CTX)
    assert both.stale_reason == "both"
    closed = derive(tf(status="COMPLETED", enriched=True, last_activity_at=NOW - timedelta(days=99),
                       status_since=NOW - timedelta(days=99)), CTX)
    assert (closed.is_stale, closed.stale_reason) == (False, None)  # a closed task is never stale
    nothing_known = derive(tf(enriched=True), CTX)
    assert nothing_known.idle_days is None and nothing_known.is_stale is False  # unknown never counts as stale
    custom = DeriveContext(now=NOW, tz=CAIRO, thresholds=Thresholds(), stale_after_days=7)
    assert derive(tf(enriched=True, last_activity_at=NOW - timedelta(days=8), status_since=NOW), custom).is_stale is True


def test_completed_late():
    due = NOW - timedelta(days=10)
    late = derive(tf(status="COMPLETED", due_at=due, completed_at=due + timedelta(hours=1)), CTX)
    on_time = derive(tf(status="COMPLETED", due_at=due, completed_at=due - timedelta(hours=1)), CTX)
    assert late.completed_late is True and on_time.completed_late is False
    assert derive(tf(status="COMPLETED", due_at=due, completed_at=None), CTX).completed_late is None  # time unknown
    assert derive(tf(status="COMPLETED", due_at=None, completed_at=NOW), CTX).completed_late is None
    assert derive(tf(status="IN_PROGRESS", due_at=due, completed_at=NOW), CTX).completed_late is None  # not completed


def test_derive_subtask():
    overdue = derive_subtask(sf(due_at=NOW - timedelta(days=4)), CTX)
    assert overdue.is_overdue is True and overdue.days_overdue == 4
    assert derive_subtask(sf(due_at=NOW - timedelta(days=4), status="DONE"), CTX).is_overdue is False  # finished
    assert derive_subtask(sf(due_at=NOW + timedelta(days=1)), CTX).is_overdue is False
    no_due = derive_subtask(sf(due_at=None), CTX)
    assert no_due.is_overdue is False and no_due.days_overdue is None
    assert derive_subtask(sf(assignee=PersonRef("p", "Pat")), CTX).fact.assignee == PersonRef("p", "Pat")


def test_derive_all_keeps_order_and_input():
    facts = [tf(id="b"), tf(id="a"), tf(id="c")]
    assert [d.fact.id for d in derive_all(facts, CTX)] == ["b", "a", "c"]
    assert derive_all([], CTX) == []
    assert facts[0].enriched is False  # facts are frozen: deriving never changes them
