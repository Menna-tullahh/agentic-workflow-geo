from __future__ import annotations

from typing import Any, Dict, Literal
from pydantic import BaseModel, Field, ConfigDict


WorkstyleKind = Literal["workplan", "shift", "unknown"]


class WorkstyleRouteDecision(BaseModel):
    """
    LLM contract: classify user intent into workplan vs shift.

    - workplan: fixed hours (from–to), NOT crossing midnight
    - shift: flexible hours, can be overnight / midnight
    - unknown: ambiguous; user must choose explicitly
    """
    model_config = ConfigDict(extra="forbid")

    kind: WorkstyleKind
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(min_length=1, max_length=280)

    # If true, UI/agent should ask user to pick explicitly (workplan/shift).
    needs_user_choice: bool = False

    # Optional: diagnostic signals for audit/debug (LLM-generated)
    signals: Dict[str, Any] = Field(default_factory=dict)
