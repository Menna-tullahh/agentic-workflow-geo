"""Turns a preset ("this_week", "last_n_days", …) into an absolute period. Pure: `now` and `tz` are parameters."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

Anchor = Literal["scheduled", "due_date", "start_date", "completed_date", "last_activity"]
WEEKDAY_INDEX = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}

_DAYS_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTHS_EN_FULL = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
                   "October", "November", "December")
_DAYS_AR = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")
_MONTHS_AR = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر",
              "نوفمبر", "ديسمبر")


@dataclass(frozen=True)
class Period:
    start: datetime | None        # aware UTC, inclusive; None = open
    end: datetime | None          # aware UTC, exclusive; None = open
    preset: str
    label_en: str                 # e.g. "this week (Sun 27 Sep – Sat 3 Oct)"
    label_ar: str


_SHIFT = {
    "today": 0, "yesterday": -1, "tomorrow": 1,
    "this_week": 0, "last_week": -1, "next_week": 1,
    "this_month": 0, "last_month": -1, "next_month": 1,
}

_PRESET_AR = {
    "today": "اليوم", "yesterday": "أمس", "tomorrow": "غدًا",
    "this_week": "هذا الأسبوع", "last_week": "الأسبوع الماضي", "next_week": "الأسبوع القادم",
    "this_month": "هذا الشهر", "last_month": "الشهر الماضي", "next_month": "الشهر القادم",
}


def _midnight_utc(day: date, tz: ZoneInfo) -> datetime:
    """Local midnight of `day` in `tz`, as aware UTC."""
    return datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc)


def _day_en(d: date) -> str:
    return f"{_DAYS_EN[d.weekday()]} {d.day} {_MONTHS_EN[d.month - 1]}"


def _day_ar(d: date) -> str:
    return f"{_DAYS_AR[d.weekday()]} {d.day} {_MONTHS_AR[d.month - 1]}"


def _date_en(d: date) -> str:
    return f"{d.day} {_MONTHS_EN[d.month - 1]} {d.year}"


def _date_ar(d: date) -> str:
    return f"{d.day} {_MONTHS_AR[d.month - 1]} {d.year}"


def _first_of_month(d: date, shift: int) -> date:
    index = d.year * 12 + (d.month - 1) + shift
    return date(index // 12, index % 12 + 1, 1)


def resolve_period(preset: str, *, now: datetime, tz: ZoneInfo, week_start: str = "sunday",
                   n_days: int | None = None, from_date: str | None = None, to_date: str | None = None) -> Period:
    """Absolute period for a preset. `start` is inclusive, `end` exclusive, both aware UTC.
    Raises ValueError for an unknown preset or week_start, a missing/invalid `n_days` (last_n_days, next_n_days),
    or `custom` without any date."""
    local = now.astimezone(tz)
    today = local.date()

    if preset in ("today", "yesterday", "tomorrow"):
        day = today + timedelta(days=_SHIFT[preset])
        return Period(_midnight_utc(day, tz), _midnight_utc(day + timedelta(days=1), tz), preset,
                      f"{preset} ({_day_en(day)})", f"{_PRESET_AR[preset]} ({_day_ar(day)})")

    if preset in ("this_week", "last_week", "next_week"):
        if week_start.lower() not in WEEKDAY_INDEX:
            raise ValueError(f"unknown week_start: {week_start!r}")
        back = (today.weekday() - WEEKDAY_INDEX[week_start.lower()]) % 7
        first = today - timedelta(days=back) + timedelta(days=7 * _SHIFT[preset])
        last = first + timedelta(days=6)
        words = preset.replace("_", " ")
        return Period(_midnight_utc(first, tz), _midnight_utc(first + timedelta(days=7), tz), preset,
                      f"{words} ({_day_en(first)} – {_day_en(last)})",
                      f"{_PRESET_AR[preset]} ({_day_ar(first)} – {_day_ar(last)})")

    if preset in ("this_month", "last_month", "next_month"):
        first = _first_of_month(today, _SHIFT[preset])
        following = _first_of_month(first, 1)
        words = preset.replace("_", " ")
        return Period(_midnight_utc(first, tz), _midnight_utc(following, tz), preset,
                      f"{words} ({_MONTHS_EN_FULL[first.month - 1]} {first.year})",
                      f"{_PRESET_AR[preset]} ({_MONTHS_AR[first.month - 1]} {first.year})")

    if preset in ("last_n_days", "next_n_days"):
        if n_days is None or n_days < 1:
            raise ValueError(f"{preset} needs n_days >= 1")
        span = timedelta(hours=24 * n_days)
        utc_now = now.astimezone(timezone.utc)
        if preset == "last_n_days":
            return Period(utc_now - span, utc_now, preset, f"the last {n_days} days", f"آخر {n_days} أيام")
        return Period(utc_now, utc_now + span, preset, f"the next {n_days} days", f"خلال الـ {n_days} أيام القادمة")

    if preset == "before_today":
        return Period(None, _midnight_utc(today, tz), preset,
                      f"before today ({_day_en(today)})", f"قبل اليوم ({_day_ar(today)})")

    if preset == "custom":
        if not from_date and not to_date:
            raise ValueError("custom needs from_date and/or to_date")
        first = date.fromisoformat(from_date) if from_date else None
        last = date.fromisoformat(to_date) if to_date else None
        start = _midnight_utc(first, tz) if first else None
        end = _midnight_utc(last + timedelta(days=1), tz) if last else None  # inclusive end date
        if first and last:
            en, ar = f"{_date_en(first)} – {_date_en(last)}", f"{_date_ar(first)} – {_date_ar(last)}"
        elif first:
            en, ar = f"from {_date_en(first)}", f"من {_date_ar(first)}"
        else:
            en, ar = f"until {_date_en(last)}", f"حتى {_date_ar(last)}"
        return Period(start, end, preset, en, ar)

    raise ValueError(f"unknown preset: {preset!r}")


def in_period(value: datetime | None, period: Period) -> bool:
    """start <= value < end; None → False."""
    if value is None:
        return False
    return (period.start is None or value >= period.start) and (period.end is None or value < period.end)


def overlaps(start_at: datetime | None, due_at: datetime | None, period: Period) -> bool:
    """scheduled anchor (D-17): start_at < period.end and due_at >= period.start.
    A missing start uses due_at; a missing due uses start_at; both missing → False."""
    if start_at is None and due_at is None:
        return False
    start_at = start_at if start_at is not None else due_at
    due_at = due_at if due_at is not None else start_at
    return (period.end is None or start_at < period.end) and (period.start is None or due_at >= period.start)
