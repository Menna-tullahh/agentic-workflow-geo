from pydantic import BaseModel, Field
from typing import Optional, Any, Dict, List

from app.orchestrator.contracts import AuditEvent


class OrchestrateRequest(BaseModel):
    message: str = Field(..., min_length=1)

    # Context required by your intake node
    org_id: str = Field(..., min_length=1)
    user_id: str = Field(..., min_length=1)
    role: str = Field(..., min_length=1)

    timezone: str = Field(default="Africa/Cairo")
    locale: str = Field(default="en-US")

    # Approval placeholder (not a real approval workflow)
    approval_granted: bool = Field(default=False)
    state_memory: Optional[Dict[str, Any]] = None


class OrchestrateResponse(BaseModel):
    request_id: str
    trace_id: str

    response_text: str

    # Expose validated intent/command at the API boundary
    intent: Dict[str, Any]
    command: Dict[str, Any]

    # Audit log is structured; returning it is useful for debugging
    audit_log: List[AuditEvent]

    state_memory: Optional[Dict[str, Any]] = None

    # Optional error object
    error: Optional[Dict[str, Any]] = None
