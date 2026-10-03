"""The real orchestrator (intake → guardrails → routing → dispatch) driving the tasks analyzer runner, with the
routing LLM faked. Checks that the runner's output merges cleanly into the orchestrator state."""
from __future__ import annotations

import pytest

from app.core.config import Settings
from app.orchestrator.contracts import Intent
from app.orchestrator.graph import build_orchestrator
from app.orchestrator.module_registry import ModuleRegistry
from app.orchestrator.state import build_initial_state
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from tests.helpers.e2e import BASE_URL, build_test_graph, full_cards_transport
from tests.helpers.fake_llm import FakeLLM

TASKS_INTENT = Intent(module="tasks_analyzer", action="query", sensitivity="read_only", confidence=1,
                      needs_clarification=False)


def _orchestrator(monkeypatch, *, understand_output, intent: Intent = TASKS_INTENT):
    routing_llm = FakeLLM([intent])
    monkeypatch.setattr("app.orchestrator.graph.LLMService", lambda **_kwargs: routing_llm)
    e2e = build_test_graph(understand_outputs=[understand_output], transport=full_cards_transport())
    registry = ModuleRegistry()
    registry.register("tasks_analyzer", e2e.runner)
    for other in ("knowledge_assistant", "workstyle"):
        registry.register(other, lambda state: (_ for _ in ()).throw(AssertionError(f"{other} must not run")))
    return build_orchestrator(Settings(_env_file=None), registry), e2e, routing_llm


def _state(message: str, *, role: str = "EMPLOYER", locale: str = "en-US"):
    return build_initial_state(message=message, employer_id="employer-1", user_id="u-1", role=role,
                               timezone="Africa/Cairo", locale=locale, authorization="Bearer TESTTOKEN",
                               taskmgmt_api_base_url=BASE_URL)


def test_orchestrator_routes_to_tasks_analyzer_and_returns_the_envelope(monkeypatch):
    shots = {s.id: s for s in load_fewshots("B")}
    graph, e2e, routing_llm = _orchestrator(monkeypatch, understand_output=shots["FS10"].output)
    final = graph.invoke(_state("How many tasks are overdue?"))

    assert final["response_text"] and final["response_text"].startswith("Overdue: 123")
    assert final["result"]["message"] == "tasks_analyzer.analytics" and final["result"]["ok"] is True
    assert final["result"]["data"]["results"][0]["topic"] == "overdue_stale"
    assert final["intent"]["module"] == "tasks_analyzer"
    assert len(routing_llm.calls) == 1 and len(e2e.llm_understand.calls) == 1

    # the runner returned only NEW audit events, so nothing is duplicated in the merged log
    events = [(e.node_name, e.event_type) for e in final["audit_log"]]
    assert events.count(("api", "request_received")) == 1
    assert [e for e in events if e[0].startswith("tasks_analyzer")][-1] == ("tasks_analyzer.answer", "answer.done")
    assert len(events) == len(set(events))


def test_orchestrator_summary_question(monkeypatch):
    shots = {s.id: s for s in load_fewshots("B")}
    graph, _, _ = _orchestrator(monkeypatch, understand_output=shots["FS09"].output)
    final = graph.invoke(_state("كيف حال مهامي؟", locale="ar-EG"))
    assert final["result"]["message"] == "tasks_analyzer.analytics" and "نظرة عامة" in final["response_text"]


def test_orchestrator_role_without_access(monkeypatch):
    shots = {s.id: s for s in load_fewshots("B")}
    graph, e2e, _ = _orchestrator(monkeypatch, understand_output=shots["FS10"].output)
    final = graph.invoke(_state("How many tasks are overdue?", role="HR_ADMIN"))
    assert final["result"]["message"] == "tasks_analyzer.limitation"
    assert final["result"]["data"]["reason"] == "ta.limit.role_no_access"
    assert e2e.transport.calls == [] and e2e.llm_understand.calls == [] and e2e.llm_answer.calls == []
