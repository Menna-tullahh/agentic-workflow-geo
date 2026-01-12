from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.orchestrator.state import build_initial_state


class ModuleExecuteRequest(BaseModel):
    message: str = Field(..., min_length=1)
    org_id: str
    user_id: str
    role: str
    timezone: str = "Africa/Cairo"
    locale: str = "en-US"
    approval_granted: bool = False


def router(prefix: str = "/v1/modules/workstyle") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["module:workstyle"])

    @r.post("/execute")
    def execute(payload: ModuleExecuteRequest, request: Request) -> dict:
        registry = request.app.state.module_registry

        state = build_initial_state(
            message=payload.message,
            org_id=payload.org_id,
            user_id=payload.user_id,
            role=payload.role,
            timezone=payload.timezone,
            locale=payload.locale,
            approval_granted=payload.approval_granted,
        )

        out = registry.get("workstyle")(state)
        state.update(out)
        return state

    return r
