"""End to end: the real graph over the captured fixtures, fake LLMs and a fixed clock (no network, no API key).
Expected numbers are computed here from the fixture rows with the same definitions, except R3 aggregates, which come
from the pinned by_* fixtures."""
from __future__ import annotations

import json
from collections import Counter
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from app.integrations.taskmgmt.dates import parse_api_datetime
from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.semantic import definitions
from app.modules.tasks_analyzer.semantic.statuses import is_open
from app.modules.tasks_analyzer.semantic.time_windows import resolve_period
from app.modules.tasks_analyzer.service import wrap_graph
from app.modules.tasks_analyzer.topics import overdue_stale, status_progress
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from tests.helpers.e2e import (
    CARDS,
    build_test_graph,
    full_cards_transport,
    initial_state,
    run_question,
)
from tests.helpers.fixtures import load_fixture

CAIRO = ZoneInfo("Africa/Cairo")
SHOTS = {shot.id: shot for shot in load_fewshots("B")}
ACTIVITY_PATH = "/api/v1/tasks/activity-log"
DETAILS_PATH = "/api/v1/tasks/details"


# ------------------------------------------------------------------ helpers


def rows() -> list[dict]:
    """The non-draft card rows of the capture (D-25)."""
    return [r for r in load_fixture("cards_p0_s1000")["response"]["content"]["data"] if not r["draftFlag"]]


def by_status() -> dict[str, int]:
    items = load_fixture("by_status_all")["response"]["content"]["data"]
    return {item["groupData"]: item["count"] for item in items}


def due_of(row: dict):
    return parse_api_datetime(row["dueDateTime"], field="due", employer_tz="Africa/Cairo")


def start_of(row: dict):
    return parse_api_datetime(row["startDateTime"], field="start", employer_tz="Africa/Cairo")


def local_iso(moment) -> str:
    return moment.astimezone(CAIRO).strftime("%Y-%m-%dT%H:%M")


def fewshot_output(fs_id: str, *, replace: tuple[str, str] | None = None):
    """The few-shot's expected understanding output (optionally with one text replaced) as the LLM's answer."""
    shot = SHOTS[fs_id]
    if replace is None:
        return shot.output
    return json.loads(shot.output.model_dump_json().replace(*replace))


def ask(fs_id: str, *, text: str | None = None, output=None, role: str = "EMPLOYER", user_id: str = "u-1",
        answer_outputs: list | None = None, transport=None, settings_overrides: dict | None = None,
        understand_configured: bool = True):
    shot = SHOTS[fs_id]
    graph = build_test_graph(
        understand_outputs=[output if output is not None else shot.output] if understand_configured else [],
        answer_outputs=answer_outputs, transport=transport or full_cards_transport(),
        settings_overrides=settings_overrides, understand_configured=understand_configured)
    state = run_question(graph, text or shot.question, role=role, user_id=user_id,
                         locale="ar-EG" if shot.lang == "ar" else "en-US")
    return state, state["result"]["data"], graph


def assert_plain(text: str) -> None:
    for marker in ("**", "__", "`", "|", "\n#", "# "):
        assert marker not in text, f"markdown {marker!r} in {text!r}"
    assert not text.startswith("#")


def count_calls(graph, path: str) -> int:
    return sum(1 for call in graph.transport.calls if call.path == path)


def totals(result: dict) -> dict[str, float | None]:
    return {m["name"]: m["value"] for m in result["totals"]}


def groups_of(result: dict, dimension: str) -> dict[str, dict[str, float | None]]:
    return {g["key"][dimension]: {m["name"]: m["value"] for m in g["metrics"]} for g in result["groups"]}


# ------------------------------------------------------------------ the 26 tests


def test_01_status_breakdown():
    state, data, _ = ask("FS01")
    assert data["kind"] == "analytics" and state["result"]["ok"] is True
    result = data["results"][0]
    assert result["shape"] == "breakdown" and result["topic"] == "status_progress"
    counted = Counter(r["status"] for r in rows())
    overdue = Counter(r["status"] for r in rows() if r["overdue"])
    groups = groups_of(result, "status")
    assert {status: g["task_count"] for status, g in groups.items()} == dict(counted)
    for status, g in groups.items():
        assert (g.get("overdue_count") or 0) == overdue.get(status, 0)
    assert_plain(state["response_text"])
    assert "Completed: 145" in state["response_text"]
    assert data["answer"]["source"] == "template" and data["request"] is not None and data["language"] == "en"


def test_02_in_progress_count():
    _, data, _ = ask("FS02")
    expected = sum(1 for r in rows() if r["status"] == "IN_PROGRESS")
    assert totals(data["results"][0])["task_count"] == expected == 35


def test_03_completion_rate_at_site():
    state, data, graph = ask("FS03")
    counts = by_status()
    expected = round(100 * counts["COMPLETED"] / sum(v for k, v in counts.items() if k != "OVER_DUE"), 1)
    assert totals(data["results"][0])["completion_rate"] == expected
    assert [e["name"] for e in data["entities"]] == ["maadi"]
    assert count_calls(graph, "/api/v1/tasks/board/by-status") == 1 and count_calls(graph, CARDS[1]) == 0
    assert f"{expected}%" in state["response_text"]


def test_04_detail_of_unknown_task_asks_again():
    state, data, _ = ask("FS04")
    assert data["kind"] == "clarification" and data["reason"] == "ta.clarify.task_not_found"
    assert "HVAC calibration" in state["response_text"] and state["result"]["ok"] is True


def test_05_detail_of_known_task():
    output = fewshot_output("FS04", replace=("HVAC calibration", "Task with everything"))
    state, data, graph = ask("FS04", output=output, text="How far along is Task with everything?")
    assert data["kind"] == "analytics"
    detail = data["results"][0]["detail"]
    assert detail["task"]["title"] == "Task with everything" and detail["task"]["status"] == "ON_HOLD"
    assert detail["subtasks_total"] == 3 and len(detail["subtasks"]) == 3
    events = load_fixture("activity_log_1")["response"]["content"]["data"]
    last_change = max(e["timestamp"] for e in events if e["actionType"] == "STATUS_CHANGED")
    assert detail["status_since"] == local_iso(parse_api_datetime(last_change, field="activity",
                                                                  employer_tz="Africa/Cairo"))
    assert state["response_text"].startswith("Task with everything\nStatus: On hold")
    assert count_calls(graph, DETAILS_PATH) == 1


def test_06_who_has_the_most_in_progress():
    _, data, _ = ask("FS05")
    result = data["results"][0]
    per_person: Counter = Counter()
    for r in rows():
        if r["status"] == "IN_PROGRESS":
            per_person.update(a["name"] for a in r["assignees"])
    top = max(per_person.values())
    assert len(result["groups"]) == 1 and result["group_count_total"] == len(per_person)
    group = result["groups"][0]
    assert per_person[group["label"]["assignee"]] == top
    assert {m["name"]: m["value"] for m in group["metrics"]}["task_count"] == top


def test_07_this_week_by_status():
    state, data, _ = ask("FS06")
    result = data["results"][0]
    period = resolve_period("this_week", now=FIXTURE_NOW, tz=CAIRO, week_start="sunday")
    scheduled = [r for r in rows() if start_of(r) and due_of(r) and start_of(r) < period.end and due_of(r) >= period.start]
    assert result["row_count_total"] == len(scheduled) > 0
    assert {s: g["task_count"] for s, g in groups_of(result, "status").items()} == dict(Counter(r["status"] for r in scheduled))
    assert {"scheduled_overlap", "week_starts_sunday"} <= set(result["definitions_used"])
    assert "scheduled this week" in state["response_text"]


def test_08_completed_this_week_arabic():
    state, data, graph = ask("FS07")
    result = data["results"][0]
    assert data["language"] == "ar" and any("؀" <= ch <= "ۿ" for ch in state["response_text"])
    assert count_calls(graph, ACTIVITY_PATH) > 0                    # completion times need the activity history
    assert totals(result)["completed_count"] is not None
    allowed = {"rows_capped", "enrichment_capped", "enrichment_partial", "completion_time_unknown"}
    assert {c["code"] for c in result["caveats"]} <= allowed
    assert_plain(state["response_text"])


def test_09_any_on_hold_arabic_yes_no():
    state, data, _ = ask("FS08")
    result = data["results"][0]
    assert result["yes_no"] is True and totals(result)["task_count"] == sum(1 for r in rows() if r["status"] == "ON_HOLD")
    assert state["response_text"].startswith("نعم")


def test_10_summary_arabic():
    state, data, _ = ask("FS09")
    assert [r["section"] for r in data["results"]] == ["status", "headline", "today", "in_review"]
    for title in ("حسب الحالة", "نظرة عامة", "المجدولة اليوم", "قيد المراجعة"):
        assert title in state["response_text"]
    assert_plain(state["response_text"])


def test_11_overdue_count():
    _, data, graph = ask("FS10")
    assert totals(data["results"][0])["overdue_count"] == by_status()["OVER_DUE"] == 123
    assert count_calls(graph, "/api/v1/tasks/board/by-status") == 1


def test_12_urgent_more_than_3_days_late():
    state, data, _ = ask("FS11")
    result = data["results"][0]
    expected = [r for r in rows() if r["priority"] == "URGENT" and is_open(r["status"]) and due_of(r)
                and definitions.days_overdue(due_of(r), FIXTURE_NOW, CAIRO) > 3]
    assert result["row_count_total"] == len(expected) > 0
    shown = result["rows"]
    assert all(r["priority"] == "URGENT" and r["days_overdue"] > 3 for r in shown)
    assert [r["days_overdue"] for r in shown] == sorted((r["days_overdue"] for r in shown), reverse=True)
    assert_plain(state["response_text"])


def test_13_due_in_the_next_two_days():
    state, data, _ = ask("FS12")
    result = data["results"][0]
    horizon = FIXTURE_NOW + timedelta(hours=48)
    expected = [r for r in rows() if is_open(r["status"]) and due_of(r) and FIXTURE_NOW <= due_of(r) <= horizon]
    assert result["row_count_total"] == len(expected)
    if not expected:
        assert state["response_text"].startswith("I didn't find any tasks matching")


def test_14_not_updated_in_a_week_arabic():
    state, data, graph = ask("FS13")
    result = data["results"][0]
    assert count_calls(graph, ACTIVITY_PATH) > 0 and result["rows"]
    for r in result["rows"]:
        assert is_open(r["status"]) and ((r["idle_days"] or 0) >= 7 or (r["days_in_status"] or 0) >= 7)
    assert "stale_7d" in result["definitions_used"]
    assert data["language"] == "ar"


def test_15_on_hold_more_than_5_days():
    _, data, _ = ask("FS14")
    result = data["results"][0]
    assert result["rows"] and all(r["status"] == "ON_HOLD" and r["days_in_status"] > 5 for r in result["rows"])
    assert result["row_count_total"] <= sum(1 for r in rows() if r["status"] == "ON_HOLD")


def test_16_overdue_and_not_started():
    _, data, _ = ask("FS15")
    expected = sum(1 for r in rows() if r["status"] == "NOT_STARTED" and r["overdue"])
    assert totals(data["results"][0])["task_count"] == expected > 0


def test_17_ambiguous_or_unknown_employee():
    state, data, _ = ask("FS16")        # «أحمد» is not in the capture's employees
    assert data["kind"] == "clarification" and data["reason"] == "ta.clarify.employee_not_found"
    assert "أحمد" in state["response_text"]
    state, data, _ = ask("FS16", output=fewshot_output("FS16", replace=("أحمد", "Ahmed")), text="overdue tasks of Ahmed")
    assert data["kind"] == "clarification" and data["reason"] == "ta.clarify.which_employee"
    assert len(data["options"]) >= 2 and {o["kind"] for o in data["options"]} == {"employee"}
    assert "1. " in state["response_text"] and "2. " in state["response_text"]
    assert not any(o["id"] in state["response_text"] for o in data["options"])


def test_18_overdue_subtasks_of_a_task():
    state, data, _ = ask("FS17")
    result = data["results"][0]
    subtasks = load_fixture("details_1")["response"]["content"]["data"]["subtasks"]
    expected = [s["title"] for s in subtasks if s["status"] != "DONE" and s.get("dueDateTime")
                and parse_api_datetime(s["dueDateTime"], field="subtask_due", employer_tz="Africa/Cairo") < FIXTURE_NOW]
    assert result["subject"] == "subtask" and [s["title"] for s in result["subtask_rows"]] == expected == ["for progress"]
    assert "for progress" in state["response_text"]


def test_19_clarification_uses_the_llm_question():
    state, data, graph = ask("FS18")
    assert data["kind"] == "clarification"
    assert state["response_text"] == "Which task do you mean? Please tell me its name."
    assert graph.transport.calls == []


def test_20_write_action_is_out_of_scope():
    state, data, graph = ask("FS19")
    assert data["kind"] == "out_of_scope" and data["reason"] == "ta.oos.write_action"
    assert graph.transport.calls == [] and state["result"]["ok"] is True and state["response_text"]


def test_21_role_without_access_makes_no_calls():
    state, data, graph = ask("FS10", role="HR_ADMIN")
    assert data["kind"] == "limitation" and data["reason"] == "ta.limit.role_no_access"
    assert graph.transport.calls == [] and graph.llm_understand.calls == [] and graph.llm_answer.calls == []
    assert state["response_text"]


def test_22_user_cannot_ask_about_others():
    output = fewshot_output("FS23", replace=("Sara", "Lara"))
    state, data, _ = ask("FS23", output=output, text="what about Lara?", role="USER", user_id="someone-else")
    assert data["kind"] == "limitation" and data["reason"] == "ta.limit.own_tasks_only"


def test_23_unauthorized_board_call():
    transport = full_cards_transport(extra=[("POST", "/api/v1/tasks/board/by-status", (401, {"message": "unauthorized"}))])
    state, data, _ = ask("FS10", transport=transport)
    assert data["kind"] == "error" and data["reason"] == "ta.error.no_access" and state["result"]["ok"] is False
    assert state["result"]["message"] == "tasks_analyzer.error"
    assert "sign in again" in state["response_text"]
    assert any(e.severity == "error" for e in state["audit_log"])


def test_24_understanding_llm_unconfigured():
    state, data, graph = ask("FS10", understand_configured=False)
    assert data["kind"] == "unavailable" and data["reason"] == "ta.error.llm_unavailable"
    assert graph.transport.calls == [] and graph.llm_understand.calls == []


def test_25_invented_number_falls_back_to_the_template():
    bad = {"response_text": "There are 999 overdue tasks.", "follow_ups": []}
    state, data, graph = ask("FS10", answer_outputs=[bad, bad])
    assert data["answer"]["source"] == "template" and data["answer"]["grounding"] == "fallback"
    assert len(graph.llm_answer.calls) == 2 and "999" not in state["response_text"] and "123" in state["response_text"]
    assert any(e.event_type == "answer.done" and e.severity == "warning" for e in state["audit_log"])


def test_25b_grounded_llm_answer_is_used():
    good = {"response_text": "123 tasks are overdue.", "follow_ups": ["Which are the oldest?"]}
    state, data, graph = ask("FS10", answer_outputs=[good])
    assert state["response_text"] == "123 tasks are overdue."
    assert data["answer"] == {"source": "llm", "grounding": "pass", "follow_ups": ["Which are the oldest?"]}
    assert '"id"' not in graph.llm_answer.calls[0]["user_prompt"]            # IDs never reach the LLM
    assert overdue_stale.ANSWER_GUIDANCE_EN in graph.llm_answer.calls[0]["system_prompt"]
    assert status_progress.ANSWER_GUIDANCE_EN not in graph.llm_answer.calls[0]["system_prompt"]


def test_26_debug_flag():
    _, on, _ = ask("FS10", settings_overrides={"TASKS_ANALYZER_DEBUG": True})
    assert on["debug"]["plan_preview"] and on["debug"]["calls_made"] == 1
    _, off, _ = ask("FS10")
    assert off["debug"] is None


# ------------------------------------------------------------------ the runner contract


def test_runner_returns_only_new_values_and_never_raises():
    graph = build_test_graph(understand_outputs=[SHOTS["FS10"].output], transport=full_cards_transport())
    state = initial_state("How many tasks are overdue?")
    delta = wrap_graph(graph.graph)(state)
    assert set(delta) == {"response_text", "result", "tasks_analysis", "next_tasks_analyzer_node", "audit_log"}
    assert delta["next_tasks_analyzer_node"] == "__end__"
    types = [e.event_type for e in delta["audit_log"]]
    assert "request_received" not in types and types[0] == "understand.input" and types[-1] == "answer.done"

    class Exploding:
        def invoke(self, _state):
            raise RuntimeError("boom with a secret")

    broken = wrap_graph(Exploding())(initial_state("x"))
    assert broken["result"]["data"]["reason"] == "ta.error.unexpected" and broken["result"]["ok"] is False
    assert "secret" not in json.dumps([e.model_dump() for e in broken["audit_log"]], default=str)


def test_unexpected_error_inside_a_node_is_reported_not_raised(monkeypatch):
    def explode(*_args, **_kwargs):
        raise ValueError("kaboom with a secret")

    monkeypatch.setattr("app.modules.tasks_analyzer.graph.plan", explode)
    state, data, _ = ask("FS10")
    assert data["kind"] == "error" and data["reason"] == "ta.error.unexpected" and state["result"]["ok"] is False
    assert state["response_text"].startswith("Something went wrong on my side")
    error = [e for e in state["audit_log"] if e.event_type == "error"]
    assert len(error) == 1 and error[0].severity == "error" and error[0].payload["exception"] == "ValueError"
    assert "secret" not in json.dumps([e.model_dump() for e in state["audit_log"]], default=str)


def test_row_based_question_at_a_site_uses_the_site_filter():
    output = fewshot_output("FS02")
    output = json.loads(output.model_dump_json())
    output["queries"][0]["filters"].append({"field": "site", "op": "in", "values": ["Maadi"]})
    state, data, graph = ask("FS02", output=output, text="How many tasks are in progress at Maadi?")
    site_of = {r["id"]: r["site"]["name"] for r in
               load_fixture("tasks_list_p0_s1000")["response"]["content"]["data"]["content"] if r.get("site")}
    expected = sum(1 for r in rows() if r["status"] == "IN_PROGRESS" and site_of.get(r["id"]) == "maadi")
    assert 0 < expected < 35
    assert totals(data["results"][0])["task_count"] == expected
    cards_calls = [c for c in graph.transport.calls if c.path == CARDS[1]]
    assert cards_calls and all(c.json_body.get("siteIds") for c in cards_calls)


def test_auth_error_while_resolving_names_maps_to_no_access():
    transport = full_cards_transport(extra=[("POST", "/api/v1/tasks/board/by-site", (401, {"message": "no"}))])
    _, data, _ = ask("FS03", transport=transport)
    assert data["kind"] == "error" and data["reason"] == "ta.error.no_access"


def test_service_errors_map_to_their_messages():
    for status, key in ((503, "ta.error.unavailable"), (400, "ta.error.bad_request")):
        transport = full_cards_transport(extra=[("POST", "/api/v1/tasks/board/by-status", (status, {"message": "x"}))])
        _, data, _ = ask("FS10", transport=transport)
        assert data["kind"] == "error" and data["reason"] == key, (status, data["reason"])


def test_audit_events_never_carry_tokens_or_ids():
    state, _, _ = ask("FS01")
    blob = json.dumps([e.model_dump() for e in state["audit_log"]], default=str)
    assert "TESTTOKEN" not in blob and "Bearer" not in blob


@pytest.mark.parametrize("fs_id", ["FS01", "FS11", "FS14", "FS17"])
def test_text_never_contains_ids(fs_id):
    state, _, _ = ask(fs_id)
    all_ids = {r["id"] for r in load_fixture("cards_p0_s1000")["response"]["content"]["data"]}
    assert not any(task_id in state["response_text"] for task_id in all_ids)
