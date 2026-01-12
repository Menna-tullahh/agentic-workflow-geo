from fastapi import APIRouter, Request
from app.api.schemas import OrchestrateRequest, OrchestrateResponse
from app.orchestrator.graph import build_orchestrator
from app.orchestrator.state import build_initial_state, state_get
from app.orchestrator.audit_sink import FileAuditSink

router = APIRouter(prefix="/v1", tags=["orchestrator"])


@router.post("/orchestrate", response_model=OrchestrateResponse)
def orchestrate(req: OrchestrateRequest, request: Request) -> OrchestrateResponse:
    settings = request.app.state.settings
    module_registry = request.app.state.module_registry

    graph = build_orchestrator(settings, module_registry)

    initial_state = build_initial_state(
        message=req.message,
        org_id=req.org_id,
        user_id=req.user_id,
        role=req.role,
        timezone=req.timezone,
        locale=req.locale,
        approval_granted=req.approval_granted,
    )

    final_state = graph.invoke(initial_state)

    if settings.audit_to_file:
        sink = FileAuditSink(settings.audit_file_path)
        sink.write_events(final_state.get("audit_log") or [])

    return OrchestrateResponse(
        request_id=state_get(final_state, "request_id"),
        trace_id=state_get(final_state, "trace_id"),
        response_text=state_get(final_state, "response_text") or "",
        intent=state_get(final_state, "intent") or {},
        command=state_get(final_state, "command") or {},
        audit_log=state_get(final_state, "audit_log") or [],
        error=state_get(final_state, "error"),
    )
