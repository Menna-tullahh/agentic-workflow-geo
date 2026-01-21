from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.orchestrator.state import build_initial_state


class ModuleExecuteRequest(BaseModel):
    message: str = Field(..., min_length=1)
    employer_id: str
    user_id: str
    role: str
    timezone: str = "Africa/Cairo"
    locale: str = "en-US"


class ReindexRequest(BaseModel):
    """Request body for rebuilding the Help Center RAG index.

    By default, the server uses:
      - HELPCENTER_DOCS_DIR for docs
      - RAG_INDEX_PATH for the on-disk index

    If you provide URLs, the server will:
      - download docs from `docs_url` (a .zip of .docx files OR a single .docx)
      - build the index to a temporary file
      - if `index_url` is provided, upload via HTTP PUT (typical presigned URL)
        otherwise it will write to RAG_INDEX_PATH
    """

    docs_url: str | None = Field(
        default=None,
        description="HTTP(S) URL of a .zip containing .docx docs, or a single .docx URL",
    )
    index_url: str | None = Field(
        default=None,
        description="HTTP(S) URL to upload the built index to (PUT). Typically a presigned URL",
    )


def router(prefix: str = "/v1/modules/knowledge-assistant") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["module:knowledge_assistant"])

    @r.post("/execute")
    def execute(payload: ModuleExecuteRequest, request: Request) -> dict:
        registry = request.app.state.module_registry
        state = build_initial_state(
            message=payload.message,
            employer_id=payload.employer_id,
            user_id=payload.user_id,
            role=payload.role,
            timezone=payload.timezone,
            locale=payload.locale,
        )

        out = registry.get("knowledge_assistant")(state)
        state.update(out)
        return state

    @r.post("/reindex")
    def reindex(payload: ReindexRequest, request: Request) -> dict:
        """
        Rebuild help-center RAG index from .docx docs.
        NOTE: In production, protect this endpoint (admin-only).
        """
        registry = request.app.state.module_registry
        # call the module runner in a special mode via app.state
        # simplest: runner exposes an attribute or we store a separate callable; we’ll do “best effort”
        runner = registry.get("knowledge_assistant")

        if hasattr(runner, "reindex"):
            return runner.reindex(docs_url=payload.docs_url, index_url=payload.index_url)  # type: ignore[attr-defined]
        return {"ok": False, "message": "Runner does not support reindex. Ensure service exposes reindex()."}

    return r
