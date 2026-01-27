from __future__ import annotations

import re
from typing import Dict, Any

from app.core.time import utc_now_iso
from app.orchestrator.policies import PolicyEngine
from app.orchestrator.contracts import ErrorResponse
from app.orchestrator.state import OrchestratorState, audit_event, state_get


# "publish" removed بالكامل (no publish in this project).
_workplan_hint = re.compile(r"\bworkplan\b|\bwork plan\b|\bplan\b", re.IGNORECASE)
_shift_hint = re.compile(r"\bshift\b", re.IGNORECASE)

_create_hint = re.compile(r"\bcreate\b|\bmake\b|\bgenerate\b", re.IGNORECASE)
_update_hint = re.compile(r"\bupdate\b|\bedit\b|\bmodify\b", re.IGNORECASE)


def authz_guardrails_node(state: OrchestratorState, policy: PolicyEngine) -> Dict[str, Any]:
    node = "authz_guardrails"

    ctx = state_get(state, "context") or {}
    role = (ctx.get("role") or "").strip()

    perms = policy.permissions_for_role(role)
    tool_policy = policy.tool_policy(role).model_dump()

    normalized = state_get(state, "normalized_message") or ""

    # Early-block heuristic: only block very explicit forbidden actions.
    explicit_workplan = bool(_workplan_hint.search(normalized))
    explicit_shift = bool(_shift_hint.search(normalized))
    explicit_workstyle = explicit_workplan or explicit_shift

    explicit_create_update = bool(_create_hint.search(normalized) or _update_hint.search(normalized))

    blocked = False
    error = None

    # Block only when it's clearly a create/update request on workstyle.
    if explicit_workstyle and explicit_create_update and not perms.can_workstyle_write:
        blocked = True
        error = ErrorResponse(
            code="forbidden",
            message="Access denied: your role is not permitted to create or update workplans or shifts.",
            details={"role": role, "timestamp": utc_now_iso()},
        ).model_dump()

    events = [
        audit_event(
            node,
            "permissions_computed",
            {
                "role": role,
                "can_workstyle_write": perms.can_workstyle_write,
                "tool_policy": tool_policy,
            },
        )
    ]

    if blocked:
        events.append(audit_event(node, "request_blocked", {"error": error}, severity="warning"))
        return {
            "tool_policy": tool_policy,
            "error": error,
            "response_text": error["message"],
            "audit_log": events,
        }

    return {
        "tool_policy": tool_policy,
        "audit_log": events,
    }
