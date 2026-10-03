from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.semantic.time_windows import in_period, overlaps, resolve_period

CAIRO = ZoneInfo("Africa/Cairo")
NOW = FIXTURE_NOW  # Sat 2026-10-03 08:00 Cairo


def local(*args: int) -> datetime:
    return datetime(*args, tzinfo=CAIRO)


def resolve(preset: str, **kwargs):
    return resolve_period(preset, now=NOW, tz=CAIRO, **kwargs)


def test_resolve_period_week_sunday():
    period = resolve("this_week")
    assert period.start == local(2026, 9, 27)
    assert period.end == local(2026, 10, 4)
    assert period.start.utcoffset() == timedelta(0) and period.end.utcoffset() == timedelta(0)  # aware UTC
    assert period.preset == "this_week"
    assert period.label_en == "this week (Sun 27 Sep – Sat 3 Oct)"
    assert "27" in period.label_ar and "3" in period.label_ar
    assert resolve("last_week").start == local(2026, 9, 20) and resolve("last_week").end == local(2026, 9, 27)
    assert resolve("next_week").start == local(2026, 10, 4) and resolve("next_week").end == local(2026, 10, 11)


def test_resolve_period_month_and_custom():
    month = resolve("this_month")
    assert month.start == local(2026, 10, 1) and month.end == local(2026, 11, 1)
    assert resolve("last_month").start == local(2026, 9, 1) and resolve("last_month").end == local(2026, 10, 1)
    assert resolve("next_month").start == local(2026, 11, 1) and resolve("next_month").end == local(2026, 12, 1)
    custom = resolve("custom", from_date="2026-09-01", to_date="2026-09-30")
    assert custom.start == local(2026, 9, 1)
    assert custom.end == local(2026, 10, 1)  # the end date is inclusive
    assert resolve("custom", from_date="2026-09-01").end is None
    assert resolve("custom", to_date="2026-09-30").start is None
    with pytest.raises(ValueError):
        resolve("custom")


def test_resolve_period_n_days():
    nxt = resolve("next_n_days", n_days=2)
    assert nxt.start == NOW and nxt.end == NOW + timedelta(hours=48)
    last = resolve("last_n_days", n_days=7)
    assert last.start == NOW - timedelta(days=7) and last.end == NOW
    for preset in ("next_n_days", "last_n_days"):
        with pytest.raises(ValueError):
            resolve(preset)
        with pytest.raises(ValueError):
            resolve(preset, n_days=0)


def test_overlaps_scheduled():
    week = resolve("this_week")
    assert overlaps(local(2026, 9, 24, 9), local(2026, 9, 28, 17), week) is True  # Thu → Mon
    assert overlaps(local(2026, 9, 14, 9), local(2026, 9, 20, 17), week) is False  # ended last week
    assert overlaps(local(2026, 10, 4, 9), local(2026, 10, 6, 17), week) is False  # starts next week
    assert overlaps(None, local(2026, 9, 29, 10), week) is True  # missing start uses due
    assert overlaps(local(2026, 9, 29, 10), None, week) is True  # missing due uses start
    assert overlaps(None, local(2026, 9, 10), week) is False
    assert overlaps(None, None, week) is False


# ---- extras (not in the P02 test table) ----


def test_today_yesterday_tomorrow_and_before_today():
    today = resolve("today")
    assert today.start == local(2026, 10, 3) and today.end == local(2026, 10, 4)
    assert today.label_en == "today (Sat 3 Oct)"
    assert resolve("yesterday").start == local(2026, 10, 2) and resolve("yesterday").end == local(2026, 10, 3)
    assert resolve("tomorrow").start == local(2026, 10, 4) and resolve("tomorrow").end == local(2026, 10, 5)
    before = resolve("before_today")
    assert before.start is None and before.end == local(2026, 10, 3)


def test_week_start_setting():
    assert resolve("this_week", week_start="monday").start == local(2026, 9, 28)
    assert resolve("this_week", week_start="saturday").start == local(2026, 10, 3)  # today is a Saturday
    assert resolve("this_week", week_start="Sunday").start == local(2026, 9, 27)
    with pytest.raises(ValueError):
        resolve("this_week", week_start="funday")


def test_month_rollover_over_new_year():
    december = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    nxt = resolve_period("next_month", now=december, tz=CAIRO)
    assert nxt.start == local(2027, 1, 1) and nxt.end == local(2027, 2, 1)
    jan = datetime(2027, 1, 10, 10, 0, tzinfo=timezone.utc)
    assert resolve_period("last_month", now=jan, tz=CAIRO).start == local(2026, 12, 1)


def test_day_with_daylight_saving_change_is_25_hours():
    berlin = ZoneInfo("Europe/Berlin")  # clocks go back on Sun 2026-10-25
    now = datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc)
    today = resolve_period("today", now=now, tz=berlin)
    assert today.end - today.start == timedelta(hours=25)
    assert today.start == datetime(2026, 10, 25, 0, 0, tzinfo=berlin)


def test_unknown_preset_raises():
    with pytest.raises(ValueError):
        resolve("next_decade")


def test_in_period_is_start_inclusive_end_exclusive():
    week = resolve("this_week")
    assert in_period(week.start, week) is True
    assert in_period(week.end - timedelta(seconds=1), week) is True
    assert in_period(week.end, week) is False
    assert in_period(week.start - timedelta(seconds=1), week) is False
    assert in_period(None, week) is False
    before = resolve("before_today")
    assert in_period(datetime(2000, 1, 1, tzinfo=timezone.utc), before) is True  # open start
    assert in_period(before.end, before) is False
