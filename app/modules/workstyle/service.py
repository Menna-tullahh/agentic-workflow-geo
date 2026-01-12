from __future__ import annotations

from typing import Callable

from app.llm.service import LLMService
from app.orchestrator.state import OrchestratorState
from app.modules.workstyle.graph import build_graph


def build_runner(settings) -> Callable[[OrchestratorState], dict]:
    """
    Runner wraps a compiled subgraph invoke.
    When workstyle grows, you only edit the workstyle folder.
    """
    llm = LLMService(
        api_key=settings.openai_api_key,
        model=settings.openai_model,
        prefer_responses_parse=settings.openai_prefer_responses_parse,
    )
    graph = build_graph(llm=llm)

    def run(state: OrchestratorState) -> dict:
        return graph.invoke(state)

    return run
