from __future__ import annotations

from typing import Any, Literal, Optional, Dict, List
from pydantic import BaseModel, Field, ConfigDict


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: str
    node_name: str
    event_type: str
    payload: Dict[str, Any] = Field(default_factory=dict)
    severity: Literal["debug", "info", "warning", "error"] = "info"


ModuleName = Literal["workstyle", "knowledge_assistant", "unknown"]
ActionName = Literal["create", "update", "publish", "query", "none"]
Sensitivity = Literal["read_only", "write", "restricted"]


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    module: ModuleName
    action: ActionName
    sensitivity: Sensitivity
    confidence: float = Field(ge=0.0, le=1.0)
    needs_clarification: bool


class ValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    field: Optional[str] = None
    severity: Literal["warning", "error"] = "error"


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool = True
    issues: List[ValidationIssue] = Field(default_factory=list)


class ApprovalsState(BaseModel):
    """
    Placeholder for future approval workflows.
    """
    model_config = ConfigDict(extra="forbid")

    required: bool = False
    granted: bool = False
    granted_by: Optional[str] = None
    granted_at: Optional[str] = None
    reason: Optional[str] = None


class ToolAccessPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["read_only", "write"] = "read_only"
    allowed_tools: List[str] = Field(default_factory=list)


# --- Commands (minimal now; extensible later) ---

class KnowledgeQueryCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_text: str


class WorkstyleCommandStub(BaseModel):
    """
    Stub command for workstyle actions; add fields later without changing orchestrator contract.
    """
    model_config = ConfigDict(extra="forbid")

    # Future fields: plan_id, title, start_date, end_date, milestones, etc.
    pass


class CommandEnvelope(BaseModel):
    """
    Unified command envelope so orchestrator always populates `command`.
    """
    model_config = ConfigDict(extra="forbid")

    module: ModuleName
    action: ActionName
    payload: Dict[str, Any] = Field(default_factory=dict)


class ResultEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    message: str
    data: Dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    details: Dict[str, Any] = Field(default_factory=dict)


class RequestContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: str
    user_id: str
    role: str
    timezone: str
    locale: str
