"""The only place in the tasks analyzer that reads the system time (PLAN §4: no `datetime.now()` elsewhere)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...  # aware UTC


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock:
    def __init__(self, at: datetime) -> None:  # `at` must be aware
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError("FixedClock needs an aware datetime")
        self._at = at.astimezone(timezone.utc)

    def now(self) -> datetime:
        return self._at


# Test default instant used across the suite (fixture capture time):
FIXTURE_NOW = datetime(2026, 10, 3, 5, 0, 0, tzinfo=timezone.utc)  # = 08:00 Africa/Cairo (UTC+3, DST)
