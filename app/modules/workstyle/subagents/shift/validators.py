from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, date, time, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

CAIRO_TZ = ZoneInfo("Africa/Cairo")


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime


def _parse_date(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    try:
        return datetime.strptime(s.strip(), "%Y-%m-%d").date()
    except Exception:
        return None


def _parse_time(s: Optional[str]) -> Optional[time]:
    if not s:
        return None
    ss = s.strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(ss, fmt).time()
        except Exception:
            continue
    return None


def _mk_interval(day: date, start_t: time, end_t: time) -> Interval:
    start_dt = datetime.combine(day, start_t, tzinfo=CAIRO_TZ)
    # overnight if end <= start
    end_day = day + timedelta(days=1) if end_t <= start_t else day
    end_dt = datetime.combine(end_day, end_t, tzinfo=CAIRO_TZ)
    if end_dt <= start_dt:
        end_dt = start_dt + timedelta(minutes=1)
    return Interval(start=start_dt, end=end_dt)


def _overlaps(a: Interval, b: Interval) -> bool:
    return a.start < b.end and b.start < a.end


def validate_not_before_now(draft: Dict[str, Any]) -> List[str]:
    """
    Validates shift start datetime >= now (Africa/Cairo).
    Uses start_date + start_time (wizard already normalizes one_time to start_date=end_date).
    """
    d0 = _parse_date(draft.get("start_date"))
    st = _parse_time(draft.get("start_time"))
    et = _parse_time(draft.get("end_time"))
    if not d0 or not st or not et:
        return []

    now = datetime.now(tz=CAIRO_TZ)
    interval = _mk_interval(d0, st, et)
    if interval.start < now:
        return ["Shift start datetime must not be before now."]
    return []


def _existing_shift_to_intervals(existing: Dict[str, Any]) -> List[Tuple[Interval, Dict[str, Any]]]:
    """
    Your API schema:
    - recurring=false => customDay is required
    - recurring=true  => startDate/endDate define a window (no weekday info provided), so we treat it as daily window.
      This is conservative; if backend later provides repeated days, we can refine.
    Times are startTime/endTime.
    """
    recurring = bool(existing.get("recurring"))
    st = _parse_time(existing.get("startTime"))
    et = _parse_time(existing.get("endTime"))
    if not st or not et:
        return []

    out: List[Tuple[Interval, Dict[str, Any]]] = []

    if not recurring:
        day = _parse_date(existing.get("customDay"))
        if not day:
            return []
        out.append((_mk_interval(day, st, et), existing))
        return out

    # recurring == true
    start_d = _parse_date(existing.get("startDate"))
    end_d = _parse_date(existing.get("endDate"))
    if not start_d or not end_d:
        return []

    # we cannot expand all days (could be large). We'll check overlap by day intersection later.
    # Return a "marker" interval for start day only; validation uses window logic.
    out.append((_mk_interval(start_d, st, et), existing))
    return out


def validate_no_overlapping_employee_shifts(
    *,
    draft: Dict[str, Any],
    employee_shifts_by_employee_id: Dict[str, List[Dict[str, Any]]],
) -> List[str]:
    """
    Blocks if any selected employee has an overlapping shift (draft or published).
    Error message includes whether the existing conflicting shift is DRAFT or PUBLISHED.
    """
    errors: List[str] = []

    d0 = _parse_date(draft.get("start_date"))
    d1 = _parse_date(draft.get("end_date")) or d0
    st = _parse_time(draft.get("start_time"))
    et = _parse_time(draft.get("end_time"))

    if not d0 or not d1 or not st or not et:
        return errors

    # For one_time: we only have one day (d0)
    is_one_time = (draft.get("recurring_choice") == "one_time")
    target_days = [d0] if is_one_time else [d0, d1] if d1 != d0 else [d0]

    employees = draft.get("employees_pending") or draft.get("employees") or []
    for emp in employees:
        if not isinstance(emp, dict):
            continue
        eid = str(emp.get("id") or "").strip()
        ename = str(emp.get("name") or eid).strip()
        if not eid:
            continue

        existing_list = employee_shifts_by_employee_id.get(eid) or []
        for existing in existing_list:
            if not isinstance(existing, dict):
                continue

            ex_recurring = bool(existing.get("recurring"))
            ex_draft = bool(existing.get("draft"))
            ex_name = str(existing.get("name") or "shift").strip()
            status = "DRAFT" if ex_draft else "PUBLISHED"

            ex_st = _parse_time(existing.get("startTime"))
            ex_et = _parse_time(existing.get("endTime"))
            if not ex_st or not ex_et:
                continue

            if not ex_recurring:
                ex_day = _parse_date(existing.get("customDay"))
                if not ex_day:
                    continue
                ex_interval = _mk_interval(ex_day, ex_st, ex_et)

                # compare against relevant days
                for td in target_days:
                    t_interval = _mk_interval(td, st, et)
                    if _overlaps(t_interval, ex_interval):
                        errors.append(
                            f"Employee '{ename}' overlaps with {status} shift '{ex_name}' on {ex_day} "
                            f"({existing.get('startTime')}–{existing.get('endTime')})."
                        )
                        break
                continue

            # existing recurring: window overlap + time overlap (conservative)
            ex_start = _parse_date(existing.get("startDate"))
            ex_end = _parse_date(existing.get("endDate"))
            if not ex_start or not ex_end:
                continue

            # If date windows intersect, check time overlap on at least one boundary day (conservative enough to block)
            if ex_end < d0 or d1 < ex_start:
                continue

            # check time overlap using d0 (or intersection start)
            probe_day = max(d0, ex_start)
            t_interval = _mk_interval(probe_day, st, et)
            ex_interval = _mk_interval(probe_day, ex_st, ex_et)
            if _overlaps(t_interval, ex_interval):
                errors.append(
                    f"Employee '{ename}' overlaps with {status} recurring shift '{ex_name}' "
                    f"within {ex_start}–{ex_end} ({existing.get('startTime')}–{existing.get('endTime')})."
                )

    return errors
