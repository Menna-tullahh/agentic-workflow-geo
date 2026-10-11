"""Builders for the end-to-end tests: the full graph over fixtures, fake LLMs and a fixed clock. No network."""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any, Sequence
from urllib.parse import urlsplit

from app.core.config import Settings
from app.integrations.taskmgmt import TaskMgmtClient
from app.integrations.taskmgmt.transport import HttpResponse
from app.modules.tasks_analyzer.clock import FIXTURE_NOW, FixedClock
from app.modules.tasks_analyzer.graph import build_graph
from app.modules.tasks_analyzer.service import wrap_graph
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from app.orchestrator.state import OrchestratorState, build_initial_state
from tests.helpers.fake_llm import FakeLLM
from tests.helpers.fake_transport import FakeTransport, RecordedCall
from tests.helpers.fixtures import load_fixture

CARDS = ("POST", "/api/v1/tasks/board/cards")
BASE_URL = "https://x/taskmgmt"
EMPTY_LOG = (200, {"content": {"data": []}})


def _card_rows() -> list[dict]:
    return copy.deepcopy(load_fixture("cards_p0_s1000")["response"]["content"]["data"])


def _site_of_task() -> dict[str, str]:
    """task id → site id (cards carry no site; the full list does)."""
    rows = load_fixture("tasks_list_p0_s1000")["response"]["content"]["data"]["content"]
    return {r["id"]: r["site"]["id"] for r in rows if r.get("site")}


class _FullCardsTransport(FakeTransport):
    """board/cards is answered from the fixture rows, narrowed ONLY by siteIds, search and assigneeEmployeeId."""

    def __init__(self, dynamic_cards: bool) -> None:
        super().__init__()
        self._dynamic_cards = dynamic_cards
        self._rows = _card_rows()
        self._site_of = _site_of_task()
        self._template = load_fixture("cards_p0_s1000")["response"]

    def _narrow(self, body: dict) -> list[dict]:
        rows = self._rows
        if body.get("siteIds"):
            sites = set(body["siteIds"])
            rows = [r for r in rows if self._site_of.get(r["id"]) in sites]
        if body.get("search"):
            needle = str(body["search"]).casefold()
            rows = [r for r in rows if needle in r["title"].casefold()]
        if body.get("assigneeEmployeeId"):
            wanted = body["assigneeEmployeeId"]
            rows = [r for r in rows if any(a["id"] == wanted for a in r["assignees"])]
        return rows

    def request(self, method: str, url: str, *, headers, params, json_body, timeout_s) -> HttpResponse:
        path = urlsplit(url).path.removeprefix("/taskmgmt")
        if self._dynamic_cards and (method, path) == CARDS:
            self.calls.append(RecordedCall(method, path, dict(params or {}), copy.deepcopy(json_body), dict(headers)))
            rows = self._narrow(json_body or {})
            page, size = int((params or {}).get("page", 0)), int((params or {}).get("size", 1000))
            total_pages = max(1, -(-len(rows) // size))
            payload = copy.deepcopy(self._template)
            payload["content"]["data"] = rows[page * size:(page + 1) * size]
            payload.update(totalElements=len(rows), totalPages=total_pages, firstPage=page == 0,
                           lastPage=page >= total_pages - 1)
            return HttpResponse(status=200, json=payload, text="")
        return super().request(method, url, headers=headers, params=params, json_body=json_body, timeout_s=timeout_s)


def full_cards_transport(*, extra: Sequence[tuple] = ()) -> FakeTransport:
    """Routes (see P09). `extra` items are (method, path, response[, match]); an extra route replaces the default
    routes of the same method and path (for board/cards, the emulated one). The other server-side filters are not emulated: P07 re-applies
    every filter, so the results must equal values computed directly from the fixture rows."""
    overridden = {(m, p) for m, p, *_ in extra}
    transport = _FullCardsTransport(dynamic_cards=CARDS not in overridden)
    for item in extra:
        method, path, response, *rest = item
        transport.add(method, path, response, match=rest[0] if rest else None)

    def is_over_due(_params: dict, body: Any) -> bool:
        return (body or {}).get("status") == "OVER_DUE"

    def default(method: str, path: str, response, *, match=None) -> None:
        if (method, path) not in overridden:          # an extra route replaces the default one
            transport.add(method, path, response, match=match)

    post = "/api/v1/tasks/board"
    default("POST", f"{post}/by-status", "by_status_all")
    default("POST", f"{post}/by-priority", "by_priority_all")
    default("POST", f"{post}/by-site", "by_site_over_due", match=is_over_due)
    default("POST", f"{post}/by-site", "by_site_all")
    default("POST", f"{post}/by-employee", "by_employee_over_due", match=is_over_due)
    default("POST", f"{post}/by-employee", "by_employee_all")
    default("POST", f"{post}/by-employee", "by_employee_all_p1")
    for n in range(6):
        details, activity = load_fixture(f"details_{n}"), load_fixture(f"activity_log_{n}")
        task_id = details["request"]["params"]["id"]
        match = (lambda tid: lambda params, _body: params.get("id") == tid)(task_id)
        default("GET", "/api/v1/tasks/details", f"details_{n}", match=match)
        default("GET", "/api/v1/tasks/activity-log", f"activity_log_{n}", match=match)
    default("GET", "/api/v1/tasks/activity-log", EMPTY_LOG)           # every other id: an empty log
    default("GET", "/api/v1/lookups/sites/employees", "lookup_site_employees")
    default("GET", "/api/v1/tasks", "tasks_list_p0_s1000")
    return transport


@dataclass
class E2EGraph:
    """The compiled graph plus the fakes it runs on (to count calls)."""
    graph: Any
    llm_understand: FakeLLM
    llm_answer: FakeLLM
    transport: FakeTransport
    settings: Settings
    clients: list[TaskMgmtClient]        # every client the graph created (one per node that talks to the API)

    def invoke(self, state: OrchestratorState) -> dict:
        return self.graph.invoke(state)

    @property
    def runner(self):
        """The orchestrator-facing runner (returns only the new values)."""
        return wrap_graph(self.graph)


def build_test_graph(*, understand_outputs: list, answer_outputs: list | None = None, transport: FakeTransport,
                     settings_overrides: dict | None = None, understand_configured: bool = True,
                     export_store=None) -> E2EGraph:
    """FakeLLM for both steps (answer_outputs=None → llm_answer unconfigured → templates), FixedClock(FIXTURE_NOW),
    a client factory over `transport`, Settings(_env_file=None, **overrides) (override keys are the env aliases,
    e.g. {"TASKS_ANALYZER_DEBUG": True}), and the export store of the PDF export (None → exporting is unavailable)."""
    settings = Settings(_env_file=None, **(settings_overrides or {}))
    llm_understand = FakeLLM(understand_outputs, configured=understand_configured)
    llm_answer = FakeLLM(answer_outputs or [], configured=answer_outputs is not None)

    clients: list[TaskMgmtClient] = []

    def client_factory(ctx) -> TaskMgmtClient:
        client = TaskMgmtClient(base_url=BASE_URL, token=(ctx.get("auth") or {}).get("authorization"),
                                language="ar" if str(ctx.get("locale") or "").startswith("ar") else "en",
                                backoff_s=0, transport=transport)
        clients.append(client)
        return client

    graph = build_graph(llm_understand=llm_understand, llm_answer=llm_answer, settings=settings,
                        client_factory=client_factory, clock=FixedClock(FIXTURE_NOW), export_store=export_store)
    return E2EGraph(graph, llm_understand, llm_answer, transport, settings, clients)


def initial_state(text: str, *, role: str = "EMPLOYER", user_id: str = "u-1", locale: str = "en-US") -> OrchestratorState:
    state = build_initial_state(
        message=text, employer_id="employer-1", user_id=user_id, role=role, timezone="Africa/Cairo", locale=locale,
        authorization="Bearer TESTTOKEN", taskmgmt_api_base_url=BASE_URL)
    state["command"] = {"module": "tasks_analyzer", "payload": {"user_text": text}}
    return state


def run_question(graph: E2EGraph, text: str, *, role: str = "EMPLOYER", user_id: str = "u-1",
                 locale: str = "en-US") -> dict:
    """Builds a minimal OrchestratorState (the context like build_initial_state, command payload) and invokes the graph."""
    return graph.invoke(initial_state(text, role=role, user_id=user_id, locale=locale))


# ---------------------------------------------------------------------- the few-shot questions as end-to-end inputs

SHOTS = {shot.id: shot for shot in load_fewshots("B")}


def fewshot_output(fs_id: str, *, replace: tuple[str, str] | None = None):
    """The few-shot's expected understanding output (optionally with one text replaced) as the LLM's answer."""
    shot = SHOTS[fs_id]
    if replace is None:
        return shot.output
    return json.loads(shot.output.model_dump_json().replace(*replace))


def ask(fs_id: str, *, text: str | None = None, output=None, role: str = "EMPLOYER", user_id: str = "u-1",
        answer_outputs: list | None = None, transport=None, settings_overrides: dict | None = None,
        understand_configured: bool = True):
    """Runs one few-shot question through the whole graph. `output` may be a list when the LLM is asked several
    times. Returns (final state, result.data, the E2EGraph)."""
    shot = SHOTS[fs_id]
    if not understand_configured:
        outputs: list = []
    elif isinstance(output, list):
        outputs = output
    else:
        outputs = [output if output is not None else shot.output]
    graph = build_test_graph(
        understand_outputs=outputs, answer_outputs=answer_outputs, transport=transport or full_cards_transport(),
        settings_overrides=settings_overrides, understand_configured=understand_configured)
    state = run_question(graph, text or shot.question, role=role, user_id=user_id,
                         locale="ar-EG" if shot.lang == "ar" else "en-US")
    return state, state["result"]["data"], graph
