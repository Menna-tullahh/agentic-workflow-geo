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


def router(prefix: str = "/v1/modules/knowledge-assistant") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["module:knowledge_assistant"])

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

        out = registry.get("knowledge_assistant")(state)
        state.update(out)
        return state

    @r.post("/reindex")
    def reindex(request: Request) -> dict:
        """
        Rebuild help-center RAG index from .docx docs.
        NOTE: In production, protect this endpoint (admin-only).
        """
        registry = request.app.state.module_registry
        # call the module runner in a special mode via app.state
        # simplest: runner exposes an attribute or we store a separate callable; we’ll do “best effort”
        runner = registry.get("knowledge_assistant")

        if hasattr(runner, "reindex"):
            return runner.reindex()  # type: ignore[attr-defined]
        return {"ok": False, "message": "Runner does not support reindex. Ensure service exposes reindex()."}

    return r
