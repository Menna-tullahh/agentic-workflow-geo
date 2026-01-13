from fastapi import APIRouter, Request
from app.api.schemas import OrchestrateRequest, OrchestrateResponse
from app.orchestrator.graph import build_orchestrator
from app.orchestrator.state import build_initial_state, state_get
from app.orchestrator.audit_sink import FileAuditSink
<<<<<<< HEAD
from app.memory.manager import StateMemoryManager
from app.orchestrator.wizard_view import build_wizard_progress_view  # NEW
=======

from app.memory.manager import StateMemoryManager
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3

router = APIRouter(prefix="/v1", tags=["orchestrator"])


@router.post("/orchestrate", response_model=OrchestrateResponse)
def orchestrate(req: OrchestrateRequest, request: Request) -> OrchestrateResponse:
    settings = request.app.state.settings
    module_registry = request.app.state.module_registry
    memory_mgr: StateMemoryManager = request.app.state.state_memory_manager

    graph = build_orchestrator(settings, module_registry)

    thread_id = memory_mgr.build_thread_id(
        org_id=req.org_id,
        user_id=req.user_id,
        channel=req.channel,
        conversation_id=req.conversation_id,
    )
    state_memory = memory_mgr.load(thread_id)

<<<<<<< HEAD
    # # Bridge: allow clients to provide confirmation input, but store it in state memory.
    # if req.workstyle_confirmation is not None:
    #     state_memory = memory_mgr.set_path(
    #         state_memory,
    #         "workstyle.confirmation",
    #         req.workstyle_confirmation.model_dump(),
    #     )
=======
    # Bridge: allow clients to provide confirmation input, but store it in state memory.
    if req.workstyle_confirmation is not None:
        state_memory = memory_mgr.set_path(
            state_memory,
            "workstyle.confirmation",
            req.workstyle_confirmation.model_dump(),
        )
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3

    initial_state = build_initial_state(
        message=req.message,
        org_id=req.org_id,
        user_id=req.user_id,
        role=req.role,
        timezone=req.timezone,
        locale=req.locale,
        approval_granted=req.approval_granted,
        workstyle_confirmation=None,
        thread_id=thread_id,
        state_memory=state_memory,
    )
    final_state = graph.invoke(initial_state)

    # Persist memory updated by nodes
<<<<<<< HEAD
    final_memory = final_state.get("state_memory") or state_memory
    memory_mgr.persist(thread_id, final_memory)

    # Log audit events (do not return them in API response)
=======
    memory_mgr.persist(thread_id, final_state.get("state_memory") or state_memory)
    
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
    if settings.audit_to_file:
        sink = FileAuditSink(settings.audit_file_path)
        sink.write_events(final_state.get("audit_log") or [])

<<<<<<< HEAD
    wizard_view = build_wizard_progress_view(final_memory)

=======
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
    return OrchestrateResponse(
        request_id=state_get(final_state, "request_id"),
        trace_id=state_get(final_state, "trace_id"),
        response_text=state_get(final_state, "response_text") or "",
        intent=state_get(final_state, "intent") or {},
        command=state_get(final_state, "command") or {},
<<<<<<< HEAD
        wizard=wizard_view,
=======
        audit_log=state_get(final_state, "audit_log") or [],
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
        error=state_get(final_state, "error"),
    )
