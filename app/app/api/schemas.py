from pydantic import BaseModel, Field
from typing import Optional, Any, Dict, List, Literal

from app.orchestrator.contracts import AuditEvent


WorkstyleType = Literal["workplan", "shift"]


class WorkstyleConfirmationInput(BaseModel):
    """
    No memory: client passes this on the *next* request to confirm.
    - confirmed=True means user explicitly agreed to proceed.
    - selection can override the model decision if user wants a different setup.
    """
    confirmed: bool = False
    selection: Optional[WorkstyleType] = None


class OrchestrateRequest(BaseModel):
    message: str = Field(..., min_length=1)

    org_id: str = Field(..., min_length=1)
    user_id: str = Field(..., min_length=1)
    role: str = Field(..., min_length=1)

    timezone: str = Field(default="Africa/Cairo")
    locale: str = Field(default="en-US")

    # Approval placeholder (still exists)
    approval_granted: bool = Field(default=False)

    # Thread identity (state memory)
    # In production, prefer an explicit conversation_id per chat thread.
    channel: str = Field(default="api")
    conversation_id: str = Field(default="default")

    # NEW: Workstyle confirmation input (no memory)
    workstyle_confirmation: Optional[WorkstyleConfirmationInput] = None


class OrchestrateResponse(BaseModel):
    request_id: str
    trace_id: str

    response_text: str

    intent: Dict[str, Any]
    command: Dict[str, Any]

    audit_log: List[AuditEvent]
    error: Optional[Dict[str, Any]] = None
