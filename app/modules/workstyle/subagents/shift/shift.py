from __future__ import annotations

from typing import Any, Dict
from app.orchestrator.state import OrchestratorState
from app.modules.workstyle.subagents.shift.shift_node import make_shift_subagent_node


def shift_subagent_node(state: OrchestratorState) -> Dict[str, Any]:
    raise RuntimeError(
        "shift_subagent_node must be created via make_shift_subagent_node(llm) inside the Workstyle graph."
    )


__all__ = ["make_shift_subagent_node"]
