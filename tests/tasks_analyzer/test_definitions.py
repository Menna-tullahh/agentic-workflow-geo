from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.integrations.taskmgmt.dates import parse_api_datetime
from app.modules.tasks_analyzer.clock import FIXTURE_NOW, FixedClock, SystemClock
from app.modules.tasks_analyzer.semantic import definitions as d
from app.modules.tasks_analyzer.semantic.definitions import ActivityEvent
from tests.helpers.fixtures import load_fixture

CAIRO = ZoneInfo("Africa/Cairo")
NOW = FIXTURE_NOW


def local(*args: int) -> datetime:
    return datetime(*args, tzinfo=CAIRO)


def ev(action: str, at: datetime, **payload) -> ActivityEvent:
    return ActivityEvent(action_type=action, at=at, payload=payload)


def test_day_diff_calendar():
    due = local(2026, 10, 2, 23, 30)
    now = local(2026, 10, 3, 0, 10)
    assert d.day_diff(now, due, CAIRO) == 1  # 40 minutes apart, but different calendar days
    assert d.day_diff(due, now, CAIRO) == -1
    assert d.day_diff(local(2026, 10, 3, 23, 59), local(2026, 10, 3, 0, 1), CAIRO) == 0
    # the zone decides the date: 22:30 UTC on the 2nd is already the 3rd in Cairo (UTC+3)
    assert d.day_diff(datetime(2026, 10, 2, 22, 30, tzinfo=timezone.utc), local(2026, 10, 2, 12, 0), CAIRO) == 1


def test_days_overdue_due_in_days():
    due = NOW - timedelta(days=3)
    assert d.days_overdue(due, NOW, CAIRO) == 3
    assert d.due_in_days(due, NOW, CAIRO) == -3
    assert d.days_overdue(None, NOW, CAIRO) is None
    assert d.due_in_days(None, NOW, CAIRO) is None
    assert d.days_overdue(NOW + timedelta(days=2), NOW, CAIRO) == 0  # never negative
    assert d.due_in_days(NOW + timedelta(days=2), NOW, CAIRO) == 2


def test_is_due_soon():
    assert d.is_due_soon("IN_PROGRESS", NOW + timedelta(hours=47), NOW, 48) is True
    assert d.is_due_soon("IN_PROGRESS", NOW + timedelta(hours=49), NOW, 48) is False
    assert d.is_due_soon("COMPLETED", NOW + timedelta(hours=47), NOW, 48) is False
    assert d.is_due_soon("IN_PROGRESS", NOW + timedelta(hours=48), NOW, 48) is True  # boundary is inclusive
    assert d.is_due_soon("IN_PROGRESS", NOW - timedelta(hours=1), NOW, 48) is False  # past due is not "soon"
    assert d.is_due_soon("IN_PROGRESS", None, NOW, 48) is False


def test_is_late_start():
    assert d.is_late_start("NOT_STARTED", NOW - timedelta(hours=1), NOW) is True
    assert d.is_late_start("IN_PROGRESS", NOW - timedelta(hours=1), NOW) is False
    assert d.is_late_start("NOT_STARTED", NOW + timedelta(hours=1), NOW) is False
    assert d.is_late_start("NOT_STARTED", None, NOW) is False


def test_progress_pct():
    assert d.progress_pct(1, 2, 0, 0, "IN_PROGRESS") == 50.0
    assert d.progress_pct(0, 0, 3, 4, "IN_PROGRESS") == 75.0
    assert d.progress_pct(0, 0, 0, 0, "COMPLETED") == 100.0
    assert d.progress_pct(0, 0, 0, 0, "IN_PROGRESS") is None
    assert d.progress_pct(1, 2, 3, 4, "IN_PROGRESS") == 50.0  # subtasks win over the checklist
    assert d.progress_pct(1, 3, 0, 0, "IN_PROGRESS") == 33.3  # one decimal


def test_last_activity_ignores_system_events():
    ten_days_ago = NOW - timedelta(days=10)
    events = [ev("COMMENT_ADDED", ten_days_ago), ev("CLIENT_PIN_SENT", NOW - timedelta(days=1))]
    assert d.last_activity_at(events, None) == ten_days_ago
    fallback = NOW - timedelta(days=40)
    assert d.last_activity_at([ev("CLIENT_PIN_SENT", NOW)], fallback) == fallback
    assert d.last_activity_at([], fallback) == fallback
    assert d.last_activity_at([], None) is None


def _events(rows: list[dict]) -> list[ActivityEvent]:
    return [
        ev(row["actionType"],
           parse_api_datetime(row["timestamp"], field="activity", employer_tz="Africa/Cairo"),
           **row["payload"])
        for row in rows
    ]


def test_status_since_and_completed_at():
    # activity_log_1: the last STATUS_CHANGED row, parsed with the P01 date rules
    log = load_fixture("activity_log_1")["response"]["content"]["data"]
    last_change = [r for r in log if r["actionType"] == "STATUS_CHANGED"][-1]
    expected = parse_api_datetime(last_change["timestamp"], field="activity", employer_tz="Africa/Cairo")
    assert d.status_since(_events(log), None) == expected
    assert d.status_since([], NOW) == NOW

    # details_5: finished by override → that event's time (activity time, local → UTC)
    details = load_fixture("details_5")["response"]["content"]["data"]
    override = next(r for r in details["activityLog"] if r["actionType"] == "COMPLETED_BY_OVERRIDE")
    override_at = parse_api_datetime(override["timestamp"], field="activity", employer_tz="Africa/Cairo")
    approved_at = parse_api_datetime(details["approval"]["approvedAt"], field="approved_at",
                                     employer_tz="Africa/Cairo")
    assert d.completed_at(_events(details["activityLog"]), approved_at) == override_at
    assert abs((override_at - approved_at).total_seconds()) < 2  # same moment, two sources
    # no completion event → fall back to approved_at; none at all → None
    assert d.completed_at([ev("COMMENT_ADDED", NOW)], approved_at) == approved_at
    assert d.completed_at([], None) is None
    # a STATUS_CHANGED to COMPLETED counts too, and the latest completion wins
    first, second = NOW - timedelta(days=2), NOW - timedelta(days=1)
    assert d.completed_at([ev("STATUS_CHANGED", first, to="COMPLETED"), ev("APPROVED", second)], None) == second
    assert d.completed_at([ev("STATUS_CHANGED", first, to="ON_HOLD")], None) is None


def test_stale_state():
    assert d.stale_state(True, 15, 3, 14) == (True, "no_activity")
    assert d.stale_state(True, 3, 20, 14) == (True, "stuck_in_status")
    assert d.stale_state(True, 15, 20, 14) == (True, "both")
    assert d.stale_state(False, 99, 99, 14) == (False, None)  # closed tasks are never stale
    assert d.stale_state(True, 3, 3, 14) == (False, None)
    assert d.stale_state(True, 14, None, 14) == (True, "no_activity")  # threshold is inclusive
    assert d.stale_state(True, None, None, 14) == (False, None)  # unknown never counts as stale


def test_overdue_bucket():
    assert [d.overdue_bucket(n) for n in (0, 1, 3, 7, 8)] == ["0-1d", "0-1d", "2-3d", "4-7d", ">7d"]
    assert d.overdue_bucket(None) is None
    assert d.overdue_bucket(2) == "2-3d" and d.overdue_bucket(4) == "4-7d" and d.overdue_bucket(400) == ">7d"


# ---- extras (not in the P02 test table) ----


def test_thresholds_defaults_and_counted_activity():
    assert d.Thresholds() == d.Thresholds(stale_after_days=14, due_soon_hours=48)
    # D-20: client PIN events, escalations and geofence flags are not human activity
    for system in ("CLIENT_PIN_SENT", "CLIENT_PIN_FAILED", "CLIENT_PIN_VERIFIED", "TASK_CREATED"):
        assert system not in d.COUNTED_ACTIVITY
    assert d.COMPLETION_ACTIONS <= d.COUNTED_ACTIVITY


def test_clock():
    assert FixedClock(NOW).now() == NOW
    cairo_eight = FixedClock(local(2026, 10, 3, 8, 0)).now()
    assert cairo_eight == NOW and cairo_eight.utcoffset() == timedelta(0)
    assert SystemClock().now().utcoffset() == timedelta(0)
    assert FIXTURE_NOW.astimezone(CAIRO).hour == 8  # 08:00 Cairo, the fixture capture time
    with pytest.raises(ValueError):
        FixedClock(datetime(2026, 10, 3, 5, 0, 0))  # a naive datetime must be rejected


def test_no_system_clock_outside_clock_py():
    root = Path(__file__).resolve().parents[2] / "app" / "modules" / "tasks_analyzer" / "semantic"
    files = sorted(root.glob("*.py"))
    assert files
    offenders = [p.name for p in files
                 if re.search(r"datetime\.now\(|utcnow\(|date\.today\(|time\.time\(", p.read_text(encoding="utf-8"))]
    assert offenders == []
