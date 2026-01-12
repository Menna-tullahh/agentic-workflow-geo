from __future__ import annotations

from typing import Callable
from app.orchestrator.state import OrchestratorState
from app.modules.workstyle.graph import build_graph


def build_runner(settings) -> Callable[[OrchestratorState], dict]:
    """
    Runner wraps a compiled subgraph invoke.
    When workstyle grows, you only edit the workstyle folder.
    """
    graph = build_graph()

    def run(state: OrchestratorState) -> dict:
        # subgraph returns partial state updates; LangGraph already merges
        return graph.invoke(state)

    return run
