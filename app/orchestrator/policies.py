from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.orchestrator.contracts import ToolAccessPolicy, ApprovalsState


Role = Literal["employee", "manager", "hr_admin", "admin"]


@dataclass(frozen=True)
class PermissionSet:
    can_workstyle_write: bool
    can_workstyle_publish: bool
    default_tool_mode: Literal["read_only", "write"]


class PolicyEngine:
    """
    Central place for org/user policy decisions.
    Extend later with org-specific policy loading.
    """

    def permissions_for_role(self, role: str) -> PermissionSet:
        r = (role or "").strip().lower()
        if r == "admin":
            return PermissionSet(can_workstyle_write=True, can_workstyle_publish=True, default_tool_mode="write")
        if r == "hr_admin":
            return PermissionSet(can_workstyle_write=True, can_workstyle_publish=True, default_tool_mode="write")
        if r == "manager":
            return PermissionSet(can_workstyle_write=True, can_workstyle_publish=False, default_tool_mode="write")
        # employee or unknown: read-only by default
        return PermissionSet(can_workstyle_write=False, can_workstyle_publish=False, default_tool_mode="read_only")

    def tool_policy(self, role: str, approvals: ApprovalsState) -> ToolAccessPolicy:
        perms = self.permissions_for_role(role)

        # Business guardrail: no DB writes without explicit approval.
        # Even if role allows "write", approvals gate actual write mode.
        if perms.default_tool_mode == "write" and approvals.granted:
            return ToolAccessPolicy(mode="write", allowed_tools=["llm"])  # tools can be expanded later
        return ToolAccessPolicy(mode="read_only", allowed_tools=["llm"])

    def is_knowledge_assistant_read_only(self) -> bool:
        # Explicit business guardrail
        return True
