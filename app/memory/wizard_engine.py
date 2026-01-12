from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from app.memory.merge import deep_merge
from app.memory.wizard import WizardState


@dataclass(frozen=True)
class StepDef:
    """Defines a wizard step.

    required_slots are expressed as dotted paths inside the wizard draft.
    Example: "office_id", "schedule.week_start_day", "buffers.clock_in_late".
    """

    step: int
    name: str
    required_slots: List[str]
    validator: Optional[Callable[[Dict[str, Any]], List[str]]] = None


@dataclass(frozen=True)
class WizardDefinition:
    scenario: str
    steps: List[StepDef]

    def step_def(self, step: int) -> Optional[StepDef]:
        for s in self.steps:
            if s.step == step:
                return s
        return None


def _get_path(obj: Dict[str, Any], path: str) -> Any:
    cur: Any = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def missing_slots(draft: Dict[str, Any], required: List[str]) -> List[str]:
    missing: List[str] = []
    for p in required:
        val = _get_path(draft, p)
        if val is None or (isinstance(val, str) and not val.strip()) or (isinstance(val, list) and len(val) == 0):
            missing.append(p)
    return missing


def step_missing(draft: Dict[str, Any], step: StepDef) -> List[str]:
    miss = missing_slots(draft, step.required_slots)
    if step.validator:
        try:
            extra = step.validator(draft)
            if extra:
                miss.extend(extra)
        except Exception:
            # Never blow up a wizard because of a validator bug.
            miss.append("__validator_error__")
    # de-duplicate while preserving order
    seen = set()
    out: List[str] = []
    for m in miss:
        if m not in seen:
            seen.add(m)
            out.append(m)
    return out


def merge_draft_and_advance(
    *,
    wizard: WizardState,
    definition: WizardDefinition,
    draft_patch: Dict[str, Any],
) -> WizardState:
    """Merge draft patch and advance step when current step is satisfied."""
    wizard.draft = deep_merge(wizard.draft, draft_patch)

    return advance_until_blocked(wizard=wizard, definition=definition)


def advance_until_blocked(*, wizard: WizardState, definition: WizardDefinition) -> WizardState:
    """Advance step-by-step as long as the current step is satisfied."""
    while True:
        step_def = definition.step_def(wizard.step)
        if not step_def:
            return wizard

        if step_missing(wizard.draft, step_def):
            return wizard

        next_step = wizard.step + 1
        if definition.step_def(next_step):
            wizard.step = next_step
            wizard.status = "in_progress"
            continue

        wizard.status = "awaiting_confirmation"
        return wizard