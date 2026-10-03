"""The single place that turns Task Management date values into aware UTC datetimes (api_notes §7)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DateField = Literal["due", "start", "subtask_due", "activity", "approved_at"]

# Q-B4 working hypothesis (api_notes §7): due/start/subtask_due/activity values are employer-local wall time;
# approved_at is UTC. Change ONLY these two sets once the DB check confirms or corrects it.
LOCAL_FIELDS: frozenset[str] = frozenset({"due", "start", "subtask_due", "activity"})
UTC_FIELDS: frozenset[str] = frozenset({"approved_at"})

_STRING_RE = re.compile(
    r"""^(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})
        (?:[T\s](?P<h>\d{2}):(?P<mi>\d{2})(?::(?P<s>\d{2})(?:[.,](?P<frac>\d+))?)?)?
        \s*(?P<tz>Z|[+-]\d{2}(?::?\d{2})?)?$""",
    re.VERBOSE | re.IGNORECASE,
)


def parse_api_datetime(value: Any, *, field: DateField, employer_tz: str) -> datetime | None:
    """Return an aware UTC datetime, or None for None / '' / unparseable input.
    Accepts:
      - "YYYY-MM-DD HH:mm:ss" (also with 'T', optional fractional seconds); interpreted per field TZ rule;
      - ISO strings WITH an offset or 'Z' (the offset wins over the field rule);
      - arrays [y, m, d] … [y, m, d, h, mi, s, ns] (ns = nanoseconds); interpreted per field TZ rule.
    Never raises. (If `employer_tz` is not a known zone, local fields fall back to UTC.)"""
    try:
        if isinstance(value, str):
            return _from_string(value, field, employer_tz)
        if isinstance(value, (list, tuple)):
            return _from_array(value, field, employer_tz)
    except (ValueError, OverflowError):
        return None
    return None


def _from_string(value: str, field: str, employer_tz: str) -> datetime | None:
    match = _STRING_RE.match(value.strip())
    if not match:
        return None
    parts = match.groupdict()
    frac = parts["frac"]
    microsecond = int(frac[:6].ljust(6, "0")) if frac else 0
    naive = datetime(
        int(parts["y"]), int(parts["m"]), int(parts["d"]),
        int(parts["h"] or 0), int(parts["mi"] or 0), int(parts["s"] or 0), microsecond,
    )
    offset = parts["tz"]
    if offset is None:
        return _localize(naive, field, employer_tz)
    if offset.upper() == "Z":
        tz = timezone.utc
    else:
        digits = offset[1:].replace(":", "")
        delta = timedelta(hours=int(digits[:2]), minutes=int(digits[2:] or 0))
        tz = timezone(delta if offset[0] == "+" else -delta)
    return naive.replace(tzinfo=tz).astimezone(timezone.utc)


def _from_array(value: list | tuple, field: str, employer_tz: str) -> datetime | None:
    if not 3 <= len(value) <= 7:
        return None
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        return None
    y, m, d, h, mi, s, ns = (list(value) + [0] * 7)[:7]
    naive = datetime(y, m, d, h, mi, s, ns // 1000)
    return _localize(naive, field, employer_tz)


def _localize(naive: datetime, field: str, employer_tz: str) -> datetime:
    """Attach the TZ the field rule says the wall time is in, then convert to UTC."""
    tz: Any = timezone.utc
    if field in LOCAL_FIELDS:
        try:
            tz = ZoneInfo(employer_tz)
        except (ZoneInfoNotFoundError, ValueError, KeyError, TypeError, OSError):
            tz = timezone.utc
    return naive.replace(tzinfo=tz).astimezone(timezone.utc)
