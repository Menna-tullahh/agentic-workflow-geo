from pydantic import BaseModel, Field
from typing import Optional, Any, Dict, List, Literal

from app.orchestrator.contracts import AuditEvent


WorkstyleType = Literal["workplan", "shift"]


<<<<<<< HEAD
# class WorkstyleConfirmationInput(BaseModel):
#     """
#     No memory: client passes this on the *next* request to confirm.
#     - confirmed=True means user explicitly agreed to proceed.
#     - selection can override the model decision if user wants a different setup.
#     """
#     confirmed: bool = False
#     selection: Optional[WorkstyleType] = None
=======
class WorkstyleConfirmationInput(BaseModel):
    """
    No memory: client passes this on the *next* request to confirm.
    - confirmed=True means user explicitly agreed to proceed.
    - selection can override the model decision if user wants a different setup.
    """
    confirmed: bool = False
    selection: Optional[WorkstyleType] = None
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3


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
<<<<<<< HEAD
    # workstyle_confirmation: Optional[WorkstyleConfirmationInput] = None




class WizardProgress(BaseModel):
    """A lightweight view of wizard progress for client UI."""
    active: bool = Field(default=False)
    scenario: Optional[str] = None
    step: Optional[int] = None
    status: Optional[str] = None

    filled_params: Dict[str, Any] = Field(default_factory=dict)

    # Missing slots from the CURRENT step onward (flattened dotted paths)
    missing_params: List[str] = Field(default_factory=list)

    # Optional: missing slots grouped by step number (string keys for JSON friendliness)
    missing_by_step: Dict[str, List[str]] = Field(default_factory=dict)

=======
    workstyle_confirmation: Optional[WorkstyleConfirmationInput] = None
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3


class OrchestrateResponse(BaseModel):
    request_id: str
    trace_id: str

    response_text: str

    intent: Dict[str, Any]
    command: Dict[str, Any]

<<<<<<< HEAD
    wizard: Optional[WizardProgress] = None

    # audit_log: List[AuditEvent]
    error: Optional[Dict[str, Any]] = None


=======
    audit_log: List[AuditEvent]
    error: Optional[Dict[str, Any]] = None
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
