from __future__ import annotations

from typing import Any, Callable, Dict
import logging

from app.llm.service import LLMService
from app.orchestrator.state import OrchestratorState
from app.modules.tasks_analyzer.graph import build_graph

logger = logging.getLogger(__name__)


def build_runner(settings) -> Callable[[OrchestratorState], Dict[str, Any]]:
    llm = LLMService(
        api_key=getattr(settings, "openai_api_key", None),
        model=getattr(settings, "openai_model", "gpt-4o-mini"),
        prefer_responses_parse=getattr(settings, "openai_prefer_responses_parse", True),
    )
    graph = build_graph(llm, settings)

    def run(state: OrchestratorState) -> Dict[str, Any]:
        return graph.invoke(state)

    return run
