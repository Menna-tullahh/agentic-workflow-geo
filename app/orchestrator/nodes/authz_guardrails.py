from __future__ import annotations

import re
from typing import Dict, Any

from app.core.time import utc_now_iso
from app.orchestrator.policies import PolicyEngine
from app.orchestrator.contracts import ErrorResponse
from app.orchestrator.state import OrchestratorState, audit_event, state_get


_publish_hint = re.compile(r"\bpublish\b", re.IGNORECASE)
_workstyle_hint = re.compile(r"\bworkstyle\b|\bplan\b", re.IGNORECASE)
_create_hint = re.compile(r"\bcreate\b|\bmake\b|\bgenerate\b", re.IGNORECASE)
_update_hint = re.compile(r"\bupdate\b|\bedit\b|\bmodify\b", re.IGNORECASE)


def authz_guardrails_node(state: OrchestratorState, policy: PolicyEngine) -> Dict[str, Any]:
    node = "authz_guardrails"

    ctx = state_get(state, "context") or {}
    role = (ctx.get("role") or "").strip()

    approvals = state_get(state, "approvals") or {}
    perms = policy.permissions_for_role(role)
    tool_policy = policy.tool_policy(role, approvals=policy_approvals_from_dict(approvals)).model_dump()

    normalized = state_get(state, "normalized_message") or ""

    # “Early block” heuristic: only blocks very explicit forbidden actions.
    # This avoids relying on free-form text for general routing, but still catches obvious violations.
    explicit_workstyle = bool(_workstyle_hint.search(normalized))
    explicit_publish = bool(_publish_hint.search(normalized))
    explicit_create_update = bool(_create_hint.search(normalized) or _update_hint.search(normalized))

    blocked = False
    error = None
    if explicit_workstyle and explicit_publish and not perms.can_workstyle_publish:
        blocked = True
        error = ErrorResponse(
            code="forbidden",
            message="You are not permitted to publish workstyles with your current role.",
            details={"role": role, "timestamp": utc_now_iso()},
        ).model_dump()
    elif explicit_workstyle and explicit_create_update and not perms.can_workstyle_write:
        blocked = True
        error = ErrorResponse(
            code="forbidden",
            message="You are not permitted to create or update workstyles with your current role.",
            details={"role": role, "timestamp": utc_now_iso()},
        ).model_dump()

    events = [
        audit_event(
            node,
            "permissions_computed",
            {
                "role": role,
                "can_workstyle_write": perms.can_workstyle_write,
                "can_workstyle_publish": perms.can_workstyle_publish,
                "tool_policy": tool_policy,
                "approvals": approvals,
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


def policy_approvals_from_dict(d: dict) -> "policy_approvals_from_dict.__annotations__":  # type: ignore
    # Minimal, isolated conversion helper to keep node SRP clean.
    from app.orchestrator.contracts import ApprovalsState
    return ApprovalsState.model_validate(d)
