from __future__ import annotations

from typing import Dict, Any

DAY_NAME_API = {
    "mon": "MONDAY",
    "tue": "TUESDAY",
    "wed": "WEDNESDAY",
    "thu": "THURSDAY",
    "fri": "FRIDAY",
    "sat": "SATURDAY",
    "sun": "SUNDAY",
}

DAY_NUMBER_API = {
    "mon": 1,
    "tue": 2,
    "wed": 3,
    "thu": 4,
    "fri": 5,
    "sat": 6,
    "sun": 7,
}

DEFAULT_IN_TIME = "09:00"
DEFAULT_OUT_TIME = "17:00"
DEFAULT_WORKING_HOURS = "08:00"
DEFAULT_HOUR = 1
DEFAULT_MINUTE = 0


def build_create_workplan_payload(draft: Dict[str, Any]) -> Dict[str, Any]:
    work_days = draft["work_days"]
    week_start = draft["week_start_day"]
    day_modes = (draft.get("day_modes") or {}).get("modes", {})

    attendance = draft.get("attendance_buffers") or {}
    breaks = draft.get("break_settings") or {}

    # ---------------- workingDays ----------------
    working_days = []
    for d in work_days:
        working_days.append({
            "dayName": DAY_NAME_API[d],
            "dayNumber": DAY_NUMBER_API[d],
            "hour": DEFAULT_HOUR,
            "minute": DEFAULT_MINUTE,
            "inTime": DEFAULT_IN_TIME,
            "outTime": DEFAULT_OUT_TIME,
            "isRemote": day_modes.get(d) == "remote",
            "workingHours": DEFAULT_WORKING_HOURS,
        })

    start_of_week = next(
        x for x in working_days if x["dayNumber"] == DAY_NUMBER_API[week_start]
    )

    # ---------------- breaks ----------------
    if breaks.get("skipped") or not breaks.get("answered"):
        break_duration = 0
        break_type = "PAID"
        break_time = "00:00"
    else:
        break_duration = breaks.get("duration_minutes") or 0
        break_type = "PAID" if breaks.get("break_type") == "paid" else "UNPAID"
        break_time = breaks.get("start_time") or "00:00"

    # ---------------- attendance buffers ----------------
    clock_in_buffer = attendance.get("clock_in_late_minutes")
    early_clock_in = attendance.get("early_clock_in_minutes")

    return {
        "arrangementType": "FIXED",
        "attendenceConfirmationEnabled": bool(draft.get("periodic_attendance")),
        "autoClockOut": True,
        "autoClockOutAfterMin": 0,

        "breakDuration": break_duration,
        "breakTime": break_time,
        "breakType": break_type,

        "clockInBuffer": clock_in_buffer or 0,
        "clockOutBuffer": 0,
        "earlyClockIn": early_clock_in or 0,

        "employerId": None,
        "officeId": draft["office_name"],
        "planName": draft["workplan_name"],

        "isClockInAllowedOnWeekendAndHolidays": True,
        "isClockInBuffer": clock_in_buffer is not None,
        "isEarlyClockIn": early_clock_in is not None,
        "isRemoteClockInAllowedOnWeekendAndHolidays": True,

        "isDefault": bool(draft.get("is_default")),
        "isStartTime": True,

        "startTime": DEFAULT_IN_TIME,
        "startOfWeek": start_of_week,

        "status": "ACTIVE",
        "totalWeekMin": len(work_days) * 8 * 60,
        "totalWeekHrs": len(work_days) * 8,
        "workingDays": working_days,
    }
