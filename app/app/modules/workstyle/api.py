from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from typing import Optional, Literal

from app.orchestrator.state import build_initial_state
from app.memory.manager import StateMemoryManager

WorkstyleType = Literal["workplan", "shift"]


class WorkstyleConfirmationInput(BaseModel):
    confirmed: bool = False
    selection: Optional[WorkstyleType] = None


class ModuleExecuteRequest(BaseModel):
    message: str = Field(..., min_length=1)
    org_id: str
    user_id: str
    role: str
    timezone: str = "Africa/Cairo"
    locale: str = "en-US"
    approval_granted: bool = False
    workstyle_confirmation: Optional[WorkstyleConfirmationInput] = None


def router(prefix: str = "/v1/modules/workstyle") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["module:workstyle"])

    @r.post("/execute")
    def execute(payload: ModuleExecuteRequest, request: Request) -> dict:
        registry = request.app.state.module_registry
        memory_mgr: StateMemoryManager = request.app.state.state_memory_manager

        thread_id = memory_mgr.build_thread_id(
            org_id=payload.org_id,
            user_id=payload.user_id,
            channel="module:workstyle",
            conversation_id="default",
        )
        state_memory = memory_mgr.load(thread_id)

        if payload.workstyle_confirmation is not None:
            state_memory = memory_mgr.set_path(
                state_memory,
                "workstyle.confirmation",
                payload.workstyle_confirmation.model_dump(),
            )

        state = build_initial_state(
            message=payload.message,
            org_id=payload.org_id,
            user_id=payload.user_id,
            role=payload.role,
            timezone=payload.timezone,
            locale=payload.locale,
            approval_granted=payload.approval_granted,
            workstyle_confirmation=None,
            thread_id=thread_id,
            state_memory=state_memory,
        )

        out = registry.get("workstyle")(state)
        state.update(out)
        memory_mgr.persist(thread_id, state.get("state_memory") or state_memory)
        return state

    return r
