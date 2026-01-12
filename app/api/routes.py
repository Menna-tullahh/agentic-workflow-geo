from fastapi import APIRouter, Request
from app.api.schemas import OrchestrateRequest, OrchestrateResponse
from app.orchestrator.graph import build_orchestrator
from app.orchestrator.state import build_initial_state, state_get
from app.orchestrator.audit_sink import FileAuditSink
from app.orchestrator.session_store import SessionKey

router = APIRouter(prefix="/v1", tags=["orchestrator"])


@router.post("/orchestrate", response_model=OrchestrateResponse)
def orchestrate(req: OrchestrateRequest, request: Request) -> OrchestrateResponse:
    settings = request.app.state.settings
    module_registry = request.app.state.module_registry
    session_store = request.app.state.session_store

    graph = build_orchestrator(settings, module_registry)

    key = SessionKey(org_id=req.org_id, user_id=req.user_id)
    server_mem = session_store.get(key) or {}


    initial_state = build_initial_state(
        message=req.message,
        org_id=req.org_id,
        user_id=req.user_id,
        role=req.role,
        timezone=req.timezone,
        locale=req.locale,
        approval_granted=req.approval_granted,
        state_memory=server_mem,  

    )

    final_state = graph.invoke(initial_state)

    final_mem = state_get(final_state, "state_memory") or {}
    if isinstance(final_mem, dict):
        session_store.set(key, final_mem)

    if final_mem.get("_clear_session") is True:
        session_store.clear(key)
        final_mem.pop("_clear_session", None)
    else:
        session_store.set(key, final_mem)
        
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
        state_memory=final_mem,
        error=state_get(final_state, "error"),

    )
