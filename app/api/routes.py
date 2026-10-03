from fastapi import APIRouter, Request, Depends
from app.api.schemas import OrchestrateRequest, OrchestrateResponse
from app.orchestrator.graph import build_orchestrator
from app.orchestrator.state import build_initial_state, state_get
from app.orchestrator.audit_sink import FileAuditSink
from app.memory.manager import StateMemoryManager
from app.orchestrator.wizard_view import build_wizard_progress_view  # NEW
from app.security.jwt_auth import require_jwt_for_orchestrate

router = APIRouter(prefix="/v1", tags=["orchestrator"])


@router.post("/orchestrate", response_model=OrchestrateResponse)
def orchestrate(req: OrchestrateRequest, request: Request,
                _claims: dict = Depends(require_jwt_for_orchestrate)
                ) -> OrchestrateResponse:
    settings = request.app.state.settings
    module_registry = request.app.state.module_registry
    memory_mgr: StateMemoryManager = request.app.state.state_memory_manager

    graph = build_orchestrator(settings, module_registry)

    thread_id = memory_mgr.build_thread_id(
        employer_id=req.employer_id,
        user_id=req.user_id,
        channel=req.channel,
        conversation_id=req.conversation_id,
    )
    state_memory = memory_mgr.load(thread_id)

    # # Bridge: allow clients to provide confirmation input, but store it in state memory.
    # if req.workstyle_confirmation is not None:
    #     state_memory = memory_mgr.set_path(
    #         state_memory,
    #         "workstyle.confirmation",
    #         req.workstyle_confirmation.model_dump(),
    #     )
    authorization = request.headers.get("Authorization")

    initial_state = build_initial_state(
        message=req.message,
        employer_id=req.employer_id,
        user_id=req.user_id,
        role=req.role,
        timezone=req.timezone,
        locale=req.locale,
        authorization=authorization,
        workplan_api_base_url=settings.workplan_api_base_url,
        workstyle_confirmation=None,
        thread_id=thread_id,
        state_memory=state_memory,
        workplan_offices_path=settings.workplan_offices_path,
        office_match_min_ratio=settings.office_match_min_ratio,
        employee_api_base_url=getattr(settings, "employee_api_base_url", None),
        shift_api_base_url=getattr(settings, "shift_api_base_url", None),
        taskmgmt_api_base_url=settings.taskmgmt_api_base_url,
    )
    final_state = graph.invoke(initial_state)

    # Persist memory updated by nodes
    final_memory = final_state.get("state_memory") or state_memory
    memory_mgr.persist(thread_id, final_memory)

    # Log audit events (do not return them in API response)
    if settings.audit_to_file:
        sink = FileAuditSink(settings.audit_file_path)
        sink.write_events(final_state.get("audit_log") or [])

    wizard_view = build_wizard_progress_view(final_memory)

    return OrchestrateResponse(
        request_id=state_get(final_state, "request_id"),
        trace_id=state_get(final_state, "trace_id"),
        response_text=state_get(final_state, "response_text") or "",
        intent=state_get(final_state, "intent") or {},
        command=state_get(final_state, "command") or {},
        result=state_get(final_state, "result") or {},
        wizard=wizard_view,
        error=state_get(final_state, "error"),
    )
