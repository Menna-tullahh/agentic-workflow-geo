from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.memory.merge import deep_merge


WizardStatus = Literal[
    "not_started",
    "in_progress",
    "awaiting_confirmation",
    "completed",
    "cancelled",
]


class WizardState(BaseModel):
    """General wizard state.

    A wizard represents a multi-turn, slot-filling process. The *draft* object is
    continuously merged as new information is collected.
    """

    model_config = ConfigDict(extra="forbid")

    scenario: str = Field(..., description="Wizard scenario key, e.g. 'workplan.create'.")
    step: int = Field(default=1, ge=1)
    status: WizardStatus = Field(default="not_started")
    draft: Dict[str, Any] = Field(default_factory=dict)
    errors: List[Dict[str, Any]] = Field(default_factory=list)

    def merge_draft(self, patch: Dict[str, Any]) -> "WizardState":
        self.draft = deep_merge(self.draft, patch)
        return self


def get_wizard(memory: Dict[str, Any]) -> Optional[WizardState]:
    raw = (memory or {}).get("wizard")
    if not raw:
        return None
    try:
        return WizardState.model_validate(raw)
    except Exception:
        return None


def set_wizard(memory: Dict[str, Any], wizard: WizardState) -> Dict[str, Any]:
    out = dict(memory or {})
    out["wizard"] = wizard.model_dump()
    return out


def ensure_wizard(memory: Dict[str, Any], *, scenario: str) -> Dict[str, Any]:
    """Ensure memory contains a wizard state for the given scenario."""
    w = get_wizard(memory)
    if w is None or w.scenario != scenario or w.status in ("completed", "cancelled"):
        w = WizardState(scenario=scenario, step=1, status="in_progress", draft={})
    return set_wizard(memory, w)
