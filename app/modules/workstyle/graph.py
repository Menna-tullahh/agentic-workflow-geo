from __future__ import annotations

from langgraph.graph import StateGraph, START, END
from app.orchestrator.state import OrchestratorState, audit_event
from app.orchestrator.contracts import ResultEnvelope


def build_graph():
    """
    Placeholder subgraph for workstyle.
    Later, expand to multiple nodes without touching orchestrator.
    """
    g = StateGraph(OrchestratorState)

    def placeholder_node(state: OrchestratorState) -> dict:
        node = "workstyle_placeholder"
        response = "Workstyle module is not implemented yet. Collected intent and command successfully."
        result = ResultEnvelope(ok=True, message="workstyle_placeholder", data={
            "intent": state.get("intent") or {},
            "command": state.get("command") or {},
        }).model_dump()
        return {
            "result": result,
            "response_text": response,
            "audit_log": [audit_event(node, "module_placeholder_returned", {"result": result})],
        }

    g.add_node("workstyle_placeholder", placeholder_node)
    g.add_edge(START, "workstyle_placeholder")
    g.add_edge("workstyle_placeholder", END)

    return g.compile()
