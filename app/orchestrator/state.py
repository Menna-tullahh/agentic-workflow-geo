from __future__ import annotations

import operator
from typing import Any, Dict, Optional
from typing_extensions import Annotated, TypedDict

from app.core.ids import new_request_id, new_trace_id
from app.core.time import utc_now_iso
from app.orchestrator.contracts import (
    AuditEvent,
    RequestContext,
    ValidationReport,
    ToolAccessPolicy,
)


class OrchestratorState(TypedDict, total=False):
    request_id: str
    trace_id: str

    # Stable thread id for state memory
    thread_id: str

    raw_message: str
    normalized_message: str
    context: Dict[str, Any]

    tool_policy: Dict[str, Any]

    # DEPRECATED: client-provided confirmation input (replaced by state_memory)
    workstyle_confirmation: Dict[str, Any]

    # NEW: persisted state memory (storage-agnostic)
    state_memory: Dict[str, Any]

    intent: Dict[str, Any]
    command: Dict[str, Any]
    result: Dict[str, Any]
    validation_report: Dict[str, Any]

    response_text: str
    error: Optional[Dict[str, Any]]

    # NEW: conditional routing key
    next_node: str

    audit_log: Annotated[list[AuditEvent], operator.add]

    # Workstyle internal routing fields (MUST be declared for LangGraph typed state)
    workstyle_decision: Dict[str, Any]
    next_workstyle_node: str

    # Tasks analyzer internal routing fields (MUST be declared for LangGraph typed state)
    tasks_analysis_decision: Dict[str, Any]
    next_tasks_analyzer_node: str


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
    employer_id: str,
    user_id: str,
    role: str,
    timezone: str,
    locale: str,
    authorization: Optional[str] = None,
    workplan_api_base_url: Optional[str] = None,
    workstyle_confirmation: Optional[dict] = None,
    thread_id: Optional[str] = None,
    state_memory: Optional[dict] = None,
    workplan_offices_path: Optional[str] = None,
    office_match_min_ratio: Optional[float] = None,
    employee_api_base_url: Optional[str] = None,
    shift_api_base_url: Optional[str] = None,
    taskmgmt_api_base_url: Optional[str] = None,
) -> OrchestratorState:
    ctx = RequestContext(
        employer_id=employer_id,
        user_id=user_id,
        role=role,
        timezone=timezone,
        locale=locale,
    ).model_dump()


    ctx["auth"] = {"authorization": authorization}
    ctx["integrations"] = {
        "workplan_api_base_url": workplan_api_base_url,
        "workplan_offices_path": workplan_offices_path,
        "office_match_min_ratio": office_match_min_ratio,
        "employee_api_base_url": employee_api_base_url,
        "shift_api_base_url": shift_api_base_url,
        "taskmgmt_api_base_url": taskmgmt_api_base_url,
    }
    # approvals = ApprovalsState(
    #     required=False,
    #     granted=False,
    #     granted_by=user_id,  
    #     granted_at=utc_now_iso(),
    #     reason="API request flag (placeholder)",
    # ).model_dump()

    vr = ValidationReport(ok=True, issues=[]).model_dump()
    tool_policy = ToolAccessPolicy(mode="read_only", allowed_tools=["llm"]).model_dump()

    return OrchestratorState(
        request_id=new_request_id(),
        trace_id=new_trace_id(),
        thread_id=thread_id or "",
        raw_message=message,
        context=ctx,
        tool_policy=tool_policy,
        workstyle_confirmation=workstyle_confirmation or {},
        state_memory=state_memory or {},
        validation_report=vr,
        audit_log=[
            audit_event("api", "request_received", {"employer_id": employer_id, "user_id": user_id, "role": role})
        ],
    )
