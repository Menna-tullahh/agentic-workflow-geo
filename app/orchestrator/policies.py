from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.orchestrator.contracts import ToolAccessPolicy


# Only roles that exist in your system (per your requirement).
Role = Literal["employer", "hr", "accountant", "product_manager"]



@dataclass(frozen=True)
class PermissionSet:
    """
    Workstyle = workplan + shift.
    No 'publish' concept exists in this project now.
    """
    can_workstyle_write: bool
    default_tool_mode: Literal["read_only", "write"]


class PolicyEngine:
    """
    Central place for org/user policy decisions.

    Current policy (hard-coded business rules):
    - employer/hr: can create workplan/shift (write)
    - accountant/product_manager: denied (read_only)
    - no other roles exist; unknown roles are denied by default.
    """

    def _normalize_role(self, role: str) -> str:
        r = (role or "").strip().lower()
        # Accept common formatting variations:
        # "product manager" -> "product_manager"
        r = r.replace("-", "_").replace(" ", "_")
        return r

    def permissions_for_role(self, role: str) -> PermissionSet:
        r = self._normalize_role(role)

        if r in {"employer", "hr"}:
            return PermissionSet(can_workstyle_write=True, default_tool_mode="write")

        # accountant / product_manager are explicitly denied
        if r in {"accountant", "product_manager"}:
            return PermissionSet(can_workstyle_write=False, default_tool_mode="read_only")

        # No other roles exist -> deny by default (safe)
        return PermissionSet(can_workstyle_write=False, default_tool_mode="read_only")

    def tool_policy(self, role: str) -> ToolAccessPolicy:
        perms = self.permissions_for_role(role)

        # Business guardrail: tool mode aligns with permission set.
        # (Your approvals layer can still gate actual DB writes later if you want.)
        if perms.default_tool_mode == "write":
            return ToolAccessPolicy(mode="write", allowed_tools=["llm"])
        return ToolAccessPolicy(mode="read_only", allowed_tools=["llm"])

    def is_knowledge_assistant_read_only(self) -> bool:
        return True
