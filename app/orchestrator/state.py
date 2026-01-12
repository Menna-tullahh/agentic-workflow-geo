from __future__ import annotations

import operator
from typing import Any, Dict, Optional
from typing_extensions import Annotated, TypedDict

from app.core.ids import new_request_id, new_trace_id
from app.core.time import utc_now_iso
from app.orchestrator.contracts import (
    AuditEvent,
    ApprovalsState,
    RequestContext,
    ValidationReport,
    ToolAccessPolicy,
)


class OrchestratorState(TypedDict, total=False):
    # Identity & tracing
    request_id: str
    trace_id: str

    # Inputs
    raw_message: str
    normalized_message: str
    context: Dict[str, Any]

    # Policies & approvals
    approvals: Dict[str, Any]
    tool_policy: Dict[str, Any]

    # Contract artifacts
    intent: Dict[str, Any]
    command: Dict[str, Any]
    result: Dict[str, Any]
    validation_report: Dict[str, Any]

    # Output
    response_text: str
    error: Optional[Dict[str, Any]]

    # Append-only audit log (reducer: list concatenation)
    audit_log: Annotated[list[AuditEvent], operator.add]
    state_memory: Dict[str, Any]


def state_get(state: OrchestratorState, key: str) -> Any:
    return state.get(key)


def audit_event(node: str, event_type: str, payload: Dict[str, Any], severity: str = "info") -> AuditEvent:
    return AuditEvent(
        timestamp=utc_now_iso(),
        node_name=node,
        event_type=event_type,
        payload=payload,
        severity=severity,  # type: ignore[arg-type]
    )


def build_initial_state(
    *,
    message: str,
    org_id: str,
    user_id: str,
    role: str,
    timezone: str,
    locale: str,
    approval_granted: bool,
    state_memory: Optional[Dict[str, Any]] = None
) -> OrchestratorState:
    ctx = RequestContext(
        org_id=org_id,
        user_id=user_id,
        role=role,
        timezone=timezone,
        locale=locale,
    ).model_dump()

    approvals = ApprovalsState(
        required=False,
        granted=approval_granted,
        granted_by=user_id if approval_granted else None,
        granted_at=utc_now_iso() if approval_granted else None,
        reason="API request flag (placeholder)",
    ).model_dump()

    # default validation report; nodes can add issues later
    vr = ValidationReport(ok=True, issues=[]).model_dump()

    # default tool policy: read-only until authz node sets it
    tool_policy = ToolAccessPolicy(mode="read_only", allowed_tools=["llm"]).model_dump()



    return OrchestratorState(
        request_id=new_request_id(),
        trace_id=new_trace_id(),
        raw_message=message,
        context=ctx,
        approvals=approvals,
        tool_policy=tool_policy,
        validation_report=vr,
        audit_log=[
            audit_event("api", "request_received", {"org_id": org_id, "user_id": user_id, "role": role})
        ],
        state_memory=state_memory

        
    )
