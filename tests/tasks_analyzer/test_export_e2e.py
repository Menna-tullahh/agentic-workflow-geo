"""P14 end to end: answers fill the analytics history; "export as pdf" snapshots it without any LLM or API call."""
from __future__ import annotations

from app.core.config import Settings
from app.modules.tasks_analyzer.service import wrap_graph
from app.orchestrator.contracts import Intent
from app.orchestrator.graph import build_orchestrator
from app.orchestrator.module_registry import ModuleRegistry
from app.orchestrator.state import build_initial_state
from app.reporting.history import HISTORY_KEY
from app.reporting.store import InMemoryExportStore
from tests.helpers.e2e import BASE_URL, SHOTS, build_test_graph, full_cards_transport, initial_state
from tests.helpers.fake_llm import FakeLLM


class Conversation:
    """Several turns on one graph, carrying the state memory like the routes do."""

    def __init__(self, understand: list[str], *, store=None, settings_overrides: dict | None = None,
                 memory: dict | None = None) -> None:
        self.graph = build_test_graph(understand_outputs=[SHOTS[fs].output for fs in understand],
                                      transport=full_cards_transport(), export_store=store,
                                      settings_overrides=settings_overrides)
        self.memory = dict(memory or {})

    def ask(self, text: str, *, locale: str = "en-US") -> tuple[dict, dict]:
        state = initial_state(text, locale=locale)
        state["state_memory"] = self.memory
        final = self.graph.invoke(state)
        self.memory = final.get("state_memory") or self.memory
        return final, final["result"]["data"]

    def ask_shot(self, fs_id: str) -> dict:
        shot = SHOTS[fs_id]
        return self.ask(shot.question, locale="ar-EG" if shot.lang == "ar" else "en-US")[1]

    @property
    def entries(self) -> list[dict]:
        return (self.memory.get(HISTORY_KEY) or {}).get("entries") or []


def test_answers_are_remembered_and_exported_in_order():
    store = InMemoryExportStore()
    chat = Conversation(["FS01", "FS04", "FS10", "FS07"], store=store)
    assert chat.ask_shot("FS01")["kind"] == "analytics"
    assert chat.ask_shot("FS04")["kind"] == "clarification"           # not remembered
    assert chat.ask_shot("FS10")["kind"] == "analytics"
    assert chat.ask_shot("FS07")["kind"] == "analytics"               # Arabic
    assert [e["question"] for e in chat.entries] == [SHOTS[f].question for f in ("FS01", "FS10", "FS07")]
    assert [e["language"] for e in chat.entries] == ["en", "en", "ar"]

    llm_calls, http_calls = len(chat.graph.llm_understand.calls), len(chat.graph.transport.calls)
    final, data = chat.ask("export this as pdf")
    assert data["kind"] == "export" and final["result"]["ok"] is True
    assert final["response_text"] == "Your report with 3 questions is ready to download."
    assert len(chat.graph.llm_understand.calls) == llm_calls and len(chat.graph.transport.calls) == http_calls
    info = data["export"]
    assert info["questions"] == 3 and info["download_url"] == f"/v1/exports/{info['export_id']}"
    record = store.get(info["export_id"])
    assert [e.question for e in record.entries] == [e["question"] for e in chat.entries]
    assert (record.employer_id, record.user_id, record.language) == ("employer-1", "u-1", "en")
    assert len(chat.entries) == 3                                       # exporting does not add to the history


def test_export_the_last_k_in_arabic():
    store = InMemoryExportStore()
    chat = Conversation(["FS01", "FS10"], store=store)
    chat.ask_shot("FS01"), chat.ask_shot("FS10")
    final, data = chat.ask("صدّر آخر ١ PDF", locale="ar-EG")
    assert data["kind"] == "export" and data["language"] == "ar" and "1" in final["response_text"]
    assert [e.question for e in store.get(data["export"]["export_id"]).entries] == [SHOTS["FS10"].question]


def test_history_is_bounded():
    chat = Conversation(["FS01", "FS02", "FS10"], settings_overrides={"ANALYTICS_HISTORY_LIMIT": 2})
    for fs in ("FS01", "FS02", "FS10"):
        chat.ask_shot(fs)
    assert [e["question"] for e in chat.entries] == [SHOTS["FS02"].question, SHOTS["FS10"].question]


def test_nothing_to_export_yet():
    chat = Conversation([], store=InMemoryExportStore())
    final, data = chat.ask("export as pdf")
    assert data["kind"] == "limitation" and data["reason"] == "ta.export.empty"
    assert chat.graph.llm_understand.calls == [] and chat.graph.transport.calls == []


def test_export_without_a_store_is_a_limitation():
    chat = Conversation(["FS10"])
    chat.ask_shot("FS10")
    _, data = chat.ask("export as pdf")
    assert data["kind"] == "limitation" and data["reason"] == "ta.export.unavailable"


def test_runner_keeps_the_rest_of_the_memory():
    graph = build_test_graph(understand_outputs=[SHOTS["FS10"].output], transport=full_cards_transport())
    state = initial_state(SHOTS["FS10"].question)
    state["state_memory"] = {"wizard": {"status": "in_progress"}}
    delta = wrap_graph(graph.graph)(state)
    assert delta["state_memory"]["wizard"] == {"status": "in_progress"}
    assert len(delta["state_memory"][HISTORY_KEY]["entries"]) == 1


def test_orchestrator_two_turns_question_then_export(monkeypatch):
    """The real orchestrator: the router sees ANALYTICS_HISTORY on the second turn, and the memory the routes persist
    carries the history from one turn to the next."""
    intent = Intent(module="tasks_analyzer", action="query", sensitivity="read_only", confidence=1,
                    needs_clarification=False)
    routing_llm = FakeLLM([intent, intent])
    monkeypatch.setattr("app.orchestrator.graph.LLMService", lambda **_kwargs: routing_llm)
    store = InMemoryExportStore()
    e2e = build_test_graph(understand_outputs=[SHOTS["FS10"].output], transport=full_cards_transport(),
                           export_store=store)
    registry = ModuleRegistry()
    registry.register("tasks_analyzer", e2e.runner)
    orchestrator = build_orchestrator(Settings(_env_file=None), registry)

    def turn(message: str, memory: dict) -> dict:
        return orchestrator.invoke(build_initial_state(
            message=message, employer_id="employer-1", user_id="u-1", role="EMPLOYER", timezone="Africa/Cairo",
            locale="en-US", authorization="Bearer TESTTOKEN", taskmgmt_api_base_url=BASE_URL, state_memory=memory))

    first = turn(SHOTS["FS10"].question, {"wizard": {}})
    assert "ANALYTICS_HISTORY" not in routing_llm.calls[0]["user_prompt"]
    second = turn("export this as pdf", first["state_memory"])
    assert "ANALYTICS_HISTORY: 1 answered" in routing_llm.calls[1]["user_prompt"]
    assert second["result"]["message"] == "tasks_analyzer.export"
    export_id = second["result"]["data"]["export"]["export_id"]
    assert store.get(export_id).entries[0].question == SHOTS["FS10"].question
    assert second["state_memory"]["wizard"] == {}


def test_history_failure_never_costs_the_answer(monkeypatch):
    def explode(**_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.modules.tasks_analyzer.graph.history_entry", explode)
    chat = Conversation(["FS10"], memory={"wizard": {"status": "x"}})
    data = chat.ask_shot("FS10")
    assert data["kind"] == "analytics" and chat.entries == [] and chat.memory == {"wizard": {"status": "x"}}
