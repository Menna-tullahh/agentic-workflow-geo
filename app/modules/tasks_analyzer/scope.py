from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

# employer/hr manage other employees' tasks; every other role only sees their own.
MANAGER_ROLES = {"employer", "hr"}


def _normalize_role(role: str) -> str:
    return (role or "").strip().lower().replace("-", "_").replace(" ", "_")


@dataclass(frozen=True)
class EmployeeScope:
    """Which employee(s) a tasks_analyzer request is allowed to see."""

    employee_ids: List[str]
    resolved: bool
    reason: Optional[str] = None  # set when resolution is incomplete (placeholder paths)


def resolve_employee_scope(
    *,
    role: str,
    user_id: str,
    employee_name_filter: Optional[str],
) -> EmployeeScope:
    normalized_role = _normalize_role(role)

    if normalized_role in MANAGER_ROLES:
        if employee_name_filter:
            # TODO: resolve employee_name -> employeeId via the employee lookup API (pending).
            return EmployeeScope(employee_ids=[], resolved=False, reason="employee_name_lookup_not_configured")
        # TODO: replace with a real "employees managed by this employer/hr user" lookup
        # once the employer API is provided. Until then a manager's team-wide view can't be resolved.
        return EmployeeScope(employee_ids=[], resolved=False, reason="manager_team_lookup_not_configured")

    # Individual contributor (employee/accountant/product_manager/...): only their own tasks.
    # Assumes the authenticated user_id doubles as the employeeId used by the task API.
    return EmployeeScope(employee_ids=[user_id], resolved=True)
