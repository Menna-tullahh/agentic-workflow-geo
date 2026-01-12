from __future__ import annotations
from typing import Dict, Any
from app.orchestrator.contracts import ResultEnvelope
from app.orchestrator.state import OrchestratorState, audit_event

def workplan_subagent_node(state: OrchestratorState) -> Dict[str, Any]:
    node = "workstyle.workplan_subagent"
    result = ResultEnvelope(ok=True, message="workplan_placeholder", data={}).model_dump()
    return {
        "result": result,
        "response_text": "Workplan subagent is not implemented yet.",
        "audit_log": [audit_event(node, "placeholder_returned", {"result": result})],
    }
