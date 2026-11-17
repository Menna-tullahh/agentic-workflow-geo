

import re
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from app.memory.manager import is_affirmative, is_negative



Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DayMode = Literal["remote", "office"]
BreakType = Literal["paid", "unpaid"]

WIZARD_SCENARIO = "workplan.create"


_WEEKDAY_ALIASES: Dict[str, Weekday] = {
    "monday": "mon",
    "mon": "mon",
    "tuesday": "tue",
    "tue": "tue",
    "tues": "tue",
    "wednesday": "wed",
    "wed": "wed",
    "thursday": "thu",
    "thu": "thu",
    "thur": "thu",
    "thurs": "thu",
    "friday": "fri",
    "fri": "fri",
    "saturday": "sat",
    "sat": "sat",
    "sunday": "sun",
    "sun": "sun",
}

_WEEKDAY_FULL: Dict[Weekday, str] = {
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
    "sat": "Saturday",
    "sun": "Sunday",
}

def _token_from_authorization(authorization: str | None) -> str | None:
    """
    Return the Authorization value exactly as provided by the client.
    No 'Bearer ' prefix stripping or injection.
    """
    auth = (authorization or "").strip()
    return auth or None



def normalize_weekday(text: str) -> Optional[Weekday]:
    t = (text or "").strip().lower()
    return _WEEKDAY_ALIASES.get(t)


def extract_weekdays(text: str) -> List[Weekday]:
    """
    Extract weekdays preserving the first-seen order as much as possible.
    """
    t = (text or "").lower()
    found: List[Weekday] = []

    for token in re.findall(r"[a-zA-Z]+", t):
        wd = normalize_weekday(token)
        if wd and wd not in found:
            found.append(wd)

    # Backstop for substrings like "thurs" inside longer tokens
    for k, v in _WEEKDAY_ALIASES.items():
        if k in t and v not in found:
            found.append(v)

    return found


def parse_bool_from_text(text: str) -> Optional[bool]:
    if is_affirmative(text):
        return True
    # if is_negative(text):
    #     return False
    t = (text or "").strip().lower()
    if t in {"no", "n", "nope"}:
        return False
    if t in {"true", "on", "enabled", "enable"}:
        return True
    if t in {"false", "off", "disabled", "disable"}:
        return False
    return None


def parse_break_type(text: str) -> Optional[BreakType]:
    t = (text or "").lower()
    # "unpaid" contains "paid", so it is checked first.
    if "unpaid" in t:
        return "unpaid"
    if "paid" in t:
        return "paid"
    return None


def _current_break_substep(draft: Dict[str, Any]) -> int:
    """
    Returns:
      1 => need duration
      2 => need type (if duration exists)
      3 => optional start time prompt (after type)
      0 => complete or skipped
    """
    bs = draft.get("break_settings") or {}
    if bs.get("answered") is True:
        return 0
    if bs.get("skipped") is True:
        return 0

    dur = bs.get("duration_minutes")
    btype = bs.get("break_type")

    if dur is None:
        return 1
    if btype not in ("paid", "unpaid"):
        return 2
    # start_time optional; we ask once
    return 3

def parse_time_hhmm(text: str) -> Optional[str]:
    """Parse a time and return HH:MM (24h)."""
    t = (text or "").lower().strip()

    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", t)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2))
        return f"{hh:02d}:{mm:02d}"

    m = re.search(r"\b([1-9]|1[0-2])\s*(am|pm)\b", t)
    if m:
        hh = int(m.group(1))
        ampm = m.group(2)
        if ampm == "pm" and hh != 12:
            hh += 12
        if ampm == "am" and hh == 12:
            hh = 0
        return f"{hh:02d}:00"

    return None


def parse_minutes(text: str) -> Optional[int]:
    t = (text or "").lower()
    m = re.search(r"\b(\d{1,3})\s*(min|mins|minute|minutes)\b", t)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(\d{1,2})\s*(h|hr|hrs|hour|hours)\b", t)
    if m:
        return int(m.group(1)) * 60
    return None



def summarize_draft(draft: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"Office: {draft.get('office_name') or '-'}")
    lines.append(f"Workplan name: {draft.get('workplan_name') or '-'}")

    wsd = draft.get("week_start_day")
    lines.append(f"Week start day: {_WEEKDAY_FULL.get(wsd, wsd) if wsd else '-'}")

    wdays = draft.get("work_days") or []
    lines.append("Working days: " + (", ".join(_WEEKDAY_FULL.get(d, d) for d in wdays) if wdays else "-"))

    dm = draft.get("day_modes") or {}
    modes = dm.get("modes") or {}
    if dm.get("answered") and modes:
        lines.append("Remote vs office:")
        for d in wdays:
            lines.append(f"- {_WEEKDAY_FULL.get(d, d)}: {modes.get(d) or '-'}")
    else:
        lines.append("Remote vs office: -")

    ab = draft.get("attendance_buffers") or {}
    if ab.get("answered"):
        lines.append("Attendance buffers:")
        lines.append(
            f"- Clock-in buffer (late min): {ab.get('clock_in_late_minutes') if ab.get('clock_in_late_minutes') is not None else '-'}"
        )
        lines.append(
            f"- Early clock-in buffer (min): {ab.get('early_clock_in_minutes') if ab.get('early_clock_in_minutes') is not None else '-'}"
        )
        lines.append(f"- Auto clock-out: {ab.get('auto_clock_out_time') or '-'}")
    else:
        lines.append("Attendance buffers: -")

    bs = draft.get("break_settings") or {}
    if bs.get("answered") and bs.get("skipped") is True:
        lines.append("Break: -")
    elif bs.get("answered"):
        dur = bs.get("duration_minutes")
        btype = bs.get("break_type")
        st = bs.get("start_time")
        lines.append("Break:")
        lines.append(f"- Duration: {dur if dur is not None else '-'} min")
        lines.append(f"- Type: {btype or '-'}")
        lines.append(f"- Start time: {st or '-'}")
    else:
        lines.append("Break: -")

    if draft.get("is_default") is not None:
        lines.append(f"Default workplan: {bool(draft.get('is_default'))}")
    else:
        lines.append("Default workplan: -")

    if draft.get("periodic_attendance") is not None:
        lines.append(f"Periodic attendance: {bool(draft.get('periodic_attendance'))}")
    else:
        lines.append("Periodic attendance: -")

    return "\n".join(lines)
