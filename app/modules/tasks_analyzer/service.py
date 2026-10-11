"""Real wiring of the tasks analyzer (LLMs, Task Management client, clock) and the orchestrator-facing runner."""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Mapping

from app.integrations.taskmgmt import TaskMgmtClient
from app.llm.service import LLMService
from app.modules.tasks_analyzer.clock import SystemClock
from app.modules.tasks_analyzer.debug_report import debug_enabled
from app.modules.tasks_analyzer.graph import build_graph, error_delta
from app.orchestrator.state import OrchestratorState
from app.reporting.store import ExportStore

logger = logging.getLogger(__name__)

Runner = Callable[[OrchestratorState], Dict[str, Any]]

# What the runner hands back to the orchestrator (everything else in the state is the orchestrator's own).
# `state_memory` carries the analytics history (the routes persist it).
OUTPUT_KEYS = ("response_text", "result", "tasks_analysis", "next_tasks_analyzer_node", "state_memory")


def wrap_graph(graph) -> Runner:
    """Turns a compiled tasks-analyzer graph into a runner that returns only what is NEW (the orchestrator's
    `audit_log` appends, so the events it already has must not be sent again). Never raises."""
    def run(state: OrchestratorState) -> Dict[str, Any]:
        already = len(state.get("audit_log") or [])
        try:
            final = graph.invoke(state)
        except Exception as exc:  # noqa: BLE001 - the nodes guard themselves; this is the last line of defence
            logger.exception("tasks_analyzer graph failed")
            delta = error_delta("tasks_analyzer", state, "ta.error.unexpected", exc=exc)
            return {key: delta[key] for key in (*OUTPUT_KEYS, "audit_log") if key in delta}
        out = {key: final[key] for key in OUTPUT_KEYS if key in final}
        out["audit_log"] = list(final.get("audit_log") or [])[already:]
        return out
    return run


def _is_arabic_locale(locale: Any) -> bool:
    return str(locale or "").lower().startswith("ar")


def log_debug_state(settings) -> None:
    """One line at start-up, so a missing or misspelled flag is visible in the log instead of a silent `debug: null`."""
    if debug_enabled(settings):
        logger.info("tasks_analyzer: debug view ON (result.data.debug is filled; TASKS_ANALYZER_DEBUG=%s, "
                    "TASKS_ANALYZER_DEBUG_PROMPTS=%s)", getattr(settings, "tasks_analyzer_debug", False),
                    getattr(settings, "tasks_analyzer_debug_prompts", False))
    else:
        logger.info("tasks_analyzer: debug view OFF (result.data.debug is null); set TASKS_ANALYZER_DEBUG=true "
                    "in .env and restart to turn it on")


def build_runner(settings, export_store: ExportStore | None = None) -> Runner:
    log_debug_state(settings)
    api_key = getattr(settings, "openai_api_key", None)
    default_model = getattr(settings, "openai_model", "gpt-4o-mini")
    prefer_parse = getattr(settings, "openai_prefer_responses_parse", True)
    llm_understand = LLMService(
        api_key=api_key, model=getattr(settings, "tasks_analyzer_understand_model", None) or default_model,
        prefer_responses_parse=prefer_parse)
    llm_answer = LLMService(
        api_key=api_key, model=getattr(settings, "tasks_analyzer_answer_model", None) or default_model,
        prefer_responses_parse=prefer_parse)

    def client_factory(ctx: Mapping[str, Any]) -> TaskMgmtClient:
        integrations = ctx.get("integrations") or {}
        return TaskMgmtClient(
            base_url=integrations.get("taskmgmt_api_base_url") or settings.taskmgmt_api_base_url,
            token=(ctx.get("auth") or {}).get("authorization"),          # the client strips "Bearer "
            language="ar" if _is_arabic_locale(ctx.get("locale")) else "en",
            timeout_s=settings.taskmgmt_timeout_s, list_timeout_s=settings.taskmgmt_list_timeout_s,
            page_size=settings.taskmgmt_page_size)

    graph = build_graph(llm_understand=llm_understand, llm_answer=llm_answer, settings=settings,
                        client_factory=client_factory, clock=SystemClock(), export_store=export_store)
    return wrap_graph(graph)
