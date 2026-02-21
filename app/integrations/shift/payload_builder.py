from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

import re

_TIME_HH_MM = re.compile(r"^\d{1,2}:\d{2}$")
_TIME_HH_MM_SS = re.compile(r"^\d{1,2}:\d{2}:\d{2}$")


def _normalize_time_hh_mm_ss(t: str) -> str:
    """
    Backend expects LocalTime; this API requires HH:MM:SS.
    Accept user input HH:MM and convert to HH:MM:SS.
    """
    tt = (t or "").strip()
    if _TIME_HH_MM_SS.match(tt):
        # pad hour if needed
        parts = tt.split(":")
        return f"{int(parts[0]):02d}:{int(parts[1]):02d}:{int(parts[2]):02d}"
    if _TIME_HH_MM.match(tt):
        hh, mm = tt.split(":")
        return f"{int(hh):02d}:{int(mm):02d}:00"
    # If malformed, return as-is (let API validate); do not guess.
    return tt


def _to_api_break_type(break_type: Optional[str]) -> Optional[str]:
    if not break_type:
        return None
    bt = break_type.strip().casefold()
    if bt == "paid":
        return "PAID"
    if bt == "unpaid":
        return "UNPAID"
    return None


def _is_overnight(start_time: str, end_time: str) -> bool:
    try:
        def parse(t: str):
            t = (t or "").strip()
            for fmt in ("%H:%M:%S", "%H:%M"):
                try:
                    return datetime.strptime(t, fmt).time()
                except ValueError:
                    continue
            raise ValueError("bad time")

        s = parse(start_time)
        e = parse(end_time)
        return e < s
    except Exception:
        return False



def build_create_shift_payload(draft: Dict[str, Any], *, draft_mode: bool) -> Dict[str, Any]:
    team_id: str = draft["team_id"]
    team_name: str = draft.get("team_name") or ""

    employees_payload: List[Dict[str, Any]] = []
    for emp in (draft.get("employees") or []):
        if not isinstance(emp, dict):
            continue
        eid = str(emp.get("id") or "").strip()
        name = str(emp.get("name") or "").strip()
        if not eid or not name:
            continue
        employees_payload.append(
            {
                "id": eid,
                "name": name,
                "teamId": team_id,
                "teamName": team_name,
                "code": emp.get("code") or "",
                "image": emp.get("image") or "",
                "imagePreSignUrl": emp.get("imagePreSignUrl") or "",
            }
        )

    b = draft.get("break") or {}
    if isinstance(b, dict) and b.get("skipped") is True:
        break_type = None
        break_minutes = 0
    else:
        break_type = _to_api_break_type((b.get("break_type") if isinstance(b, dict) else None))
        break_minutes = int((b.get("duration_minutes") if isinstance(b, dict) else 0) or 0)

    start_time = _normalize_time_hh_mm_ss(draft["start_time"])
    end_time = _normalize_time_hh_mm_ss(draft["end_time"])


    return {
        "name": draft["shift_name"],
        "draft": bool(draft_mode),
        "recurring": bool(draft.get("recurring")),
        "recurringStyle": draft.get("recurring_style"),  # WEEKLY | MONTHLY | None
        "startDate": draft["start_date"],
        "endDate": draft["end_date"],
        "startTime": start_time,
        "endTime": end_time,
        "customDay": draft["start_date"] if not draft.get("recurring") else None,
        "overnight": _is_overnight(start_time, end_time),
        "office": {"id": draft["office_id"], "name": draft.get("office_name") or draft["office_id"]},
        "team": [{"id": team_id, "name": team_name}],
        "employees": employees_payload,
        "breakType": break_type,
        "breakDurationInMinutes": break_minutes,
        "allowClockInOnDayOff": True,
    }
