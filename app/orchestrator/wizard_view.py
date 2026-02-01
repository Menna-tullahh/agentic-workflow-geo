from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from app.memory.wizard import get_wizard
from app.memory.wizard_engine import step_missing


def _definition_for_scenario(scenario: str):
    """
    Map wizard scenario -> definition.
    Keep imports local to avoid module import side effects at startup.
    """
    if scenario == "workplan.create":
        from app.modules.workstyle.subagents.workplan.workplan_wizard import workplan_wizard_definition
        return workplan_wizard_definition()
    return None


def build_wizard_progress_view(state_memory: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    wiz = get_wizard(state_memory or {})
    if wiz is None:
        return None

    active = wiz.status in ("in_progress", "awaiting_confirmation")

    filled_params = dict(wiz.draft or {})

    missing_params: List[str] = []
    missing_by_step: Dict[str, List[str]] = {}

    definition = _definition_for_scenario(wiz.scenario)
    if definition is not None:
        # Compute missing slots starting from CURRENT step onward.
        for step_def in definition.steps:
            if step_def.step < wiz.step:
                continue
            miss = step_missing(wiz.draft or {}, step_def)
            if miss:
                missing_by_step[str(step_def.step)] = miss
                for m in miss:
                    if m not in missing_params:
                        missing_params.append(m)

    return {
        "active": active,
        "scenario": wiz.scenario,
        "step": wiz.step,
        "status": wiz.status,
        "filled_params": filled_params,
        "missing_params": missing_params,
        "missing_by_step": missing_by_step,
    }
