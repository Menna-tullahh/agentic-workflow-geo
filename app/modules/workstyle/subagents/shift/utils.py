from __future__ import annotations

from typing import Any, Dict, Optional

WIZARD_SCENARIO = "shift.create"


def _token_from_authorization(authorization: str | None) -> str | None:
    """
    Return the Authorization value exactly as provided by the client.
    No 'Bearer ' prefix stripping or injection.
    """
    auth = (authorization or "").strip()
    return auth or None

def summarize_draft(d: Dict[str, Any]) -> str:
    """Human-readable summary shown in confirmation step (same idea as workplan)."""
    lines: list[str] = []

    def add(label: str, value: Any) -> None:
        if value is None or value == "" or value == []:
            return
        lines.append(f"- {label}: {value}")

    add("Shift name", d.get("shift_name"))
    add("Recurrence", d.get("recurring_choice"))
    add("Start date", d.get("start_date"))
    add("End date", d.get("end_date"))
    add("Start time", d.get("start_time"))
    add("End time", d.get("end_time"))

    office_name = d.get("office_name") or d.get("office_id")
    add("Office", office_name)

    team_name = d.get("team_name") or d.get("team_id")
    add("Team", team_name)

    emps = d.get("employees") or []
    if emps:
        emp_names = [str(x.get("name") or x.get("id") or "").strip() for x in emps if isinstance(x, dict)]
        emp_names = [x for x in emp_names if x]
        if emp_names:
            add("Employees", ", ".join(emp_names))

    b = d.get("break") or {}
    if isinstance(b, dict):
        if b.get("skipped") is True:
            add("Break", "Skipped")
        else:
            add("Break type", b.get("break_type"))
            add("Break duration (min)", b.get("duration_minutes"))

    return "\n".join(lines) if lines else "(no data)"
