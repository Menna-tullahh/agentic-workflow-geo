"""The debug view (`result.data.debug`): its layout, what each section shows, and what it must never show."""
from __future__ import annotations

import json
import re
import threading
from collections import Counter

import pytest

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.debug_report import DebugTrace
from app.modules.tasks_analyzer.service import wrap_graph
from app.modules.tasks_analyzer.tracing import MAX_HTTP_LISTED, CallLog, summarize_http
from app.modules.tasks_analyzer.understanding.prompt import build_system_prompt
from tests.helpers.e2e import (
    SHOTS,
    ask,
    build_test_graph,
    fewshot_output,
    full_cards_transport,
    initial_state,
)
from tests.helpers.fixtures import load_fixture

DEBUG = {"TASKS_ANALYZER_DEBUG": True}
BY_STATUS = "/api/v1/tasks/board/by-status"
TOP_LEVEL = ["schema_version", "overview", "pipeline", "api_calls", "timeline", "request", "understanding",
             "resolution", "plan", "execution", "compute", "answer", "settings", "audit"]
STEPS = ["understand", "resolve", "plan", "execute", "compute", "answer"]


def run(fs_id: str, **kwargs):
    """(final state, result.data, debug, graph) with debugging on."""
    overrides = {**DEBUG, **kwargs.pop("settings_overrides", {})}
    state, data, graph = ask(fs_id, settings_overrides=overrides, **kwargs)
    return state, data, data["debug"], graph


def statuses(debug: dict) -> dict[str, str]:
    return {entry["step"]: entry["status"] for entry in debug["pipeline"]}


def http_signature(entry: dict) -> str:
    return json.dumps([entry["method"], entry["path"], entry["params"], entry["body"]], sort_keys=True)


def all_http(debug: dict) -> list[dict]:
    resolution = ((debug.get("resolution") or {}).get("lookups") or {}).get("http") or {"requests": []}
    execution = (debug.get("execution") or {}).get("http") or {"requests": []}
    return [*resolution["requests"], *execution["requests"]]


# ------------------------------------------------------------------ on / off


def test_debug_is_off_by_default_and_nothing_is_collected():
    state, data, graph = ask("FS10")
    assert data["debug"] is None
    assert "debug" not in state["tasks_analysis"]
    assert graph.clients and all(client._observer is None for client in graph.clients)    # no tracing attached
    _, _, _, traced = run("FS10")
    assert traced.clients and all(client._observer is not None for client in traced.clients)


def test_a_disabled_trace_ignores_everything():
    trace = DebugTrace(False)
    called = []
    trace.put("understanding", lambda: called.append("built") or {})
    trace.start("node")
    trace.finish("continue")
    assert called == [] and trace.export() is None and trace.data == {}
    assert trace.build(question="q", kind="analytics", reason=None, language="en", finished_in="n", audit=[],
                       settings=None, models={}) is None


# ------------------------------------------------------------------ layout


def test_layout_of_a_successful_answer():
    state, data, debug, _ = run("FS10")
    assert list(debug) == TOP_LEVEL and debug["schema_version"] == 1
    assert data["kind"] == "analytics" and state["result"]["data"]["debug"] is debug
    json.dumps(state["result"], ensure_ascii=False)            # the whole response is plain JSON


def test_overview():
    _, _, debug, graph = run("FS10")
    overview = debug["overview"]
    assert overview["question"] == "How many tasks are overdue?" and overview["language"] == "en"
    assert (overview["kind"], overview["ok"], overview["reason"]) == ("analytics", True, None)
    assert overview["finished_in"] == "tasks_analyzer.answer"
    assert overview["llm_calls"] == {"understand": 1, "answer": 0}
    assert overview["http"]["requests"] == len(graph.transport.calls) == 1
    assert overview["logical_calls"] == {"made": 1, "cache_hits": 0}
    assert overview["strategies"] == ["R3a"] and overview["queries"] == 1
    assert overview["results"][0]["totals"] == {"overdue_count": 123.0}
    assert overview["total_ms"] == sum(entry["elapsed_ms"] for entry in debug["timeline"])
    assert overview["warnings"] == ["the answering LLM is not configured: the template answered"]


def test_pipeline_of_a_successful_answer():
    _, _, debug, _ = run("FS10")
    assert [e["step"] for e in debug["pipeline"]] == STEPS
    assert [e["part"] for e in debug["pipeline"]] == ["P03", "P04", "P05", "P06", "P07", "P08"]
    assert {e["status"] for e in debug["pipeline"]} == {"ok"}
    assert all(e["summary"] and e["elapsed_ms"] is not None for e in debug["pipeline"])
    assert debug["pipeline"][2]["summary"] == "Q0 R3a totals · 1 planned call(s)"
    assert debug["pipeline"][3]["summary"] == "1 call(s) · 1 HTTP request(s) · 0 cache hit(s)"


def test_timeline_follows_the_nodes():
    _, _, debug, _ = run("FS10")
    nodes = ["tasks_analyzer.understand", "tasks_analyzer.resolve", "tasks_analyzer.run", "tasks_analyzer.answer"]
    assert [e["node"] for e in debug["timeline"]] == nodes
    assert [e["outcome"] for e in debug["timeline"]] == ["continue", "continue", "continue", "done"]
    assert all(e["elapsed_ms"] >= 0 and "T" in e["started_at"] for e in debug["timeline"])


def test_request_section():
    _, _, debug, _ = run("FS10")
    request = debug["request"]
    assert request["message"] == "How many tasks are overdue?"
    assert request["context"] == {"user_id": "u-1", "employer_id": "employer-1", "role": "EMPLOYER",
                                  "timezone": "Africa/Cairo", "locale": "en-US"}
    assert request["role"]["canonical"] == "EMPLOYER" and request["role"]["scope"] == "all"
    assert request["clock"]["now_utc"] == FIXTURE_NOW.isoformat() and request["clock"]["week_start"] == "sunday"
    assert request["clock"]["now_local"] == "2026-10-03T08:00:00+03:00"
    assert request["thresholds"] == {"stale_after_days": 14, "due_soon_hours": 48}
    assert request["authorization"] == {"present": True, "incoming_bearer_prefix": True}


def test_audit_section_has_the_events_of_the_whole_request():
    state, _, debug, _ = run("FS10")
    events = [(e["node_name"], e["event_type"]) for e in debug["audit"]]
    assert events[0] == ("api", "request_received")
    assert events[-1] == ("tasks_analyzer.answer", "answer.done")
    assert ("tasks_analyzer.run", "run.plan") in events and ("tasks_analyzer.resolve", "resolve.outcome") in events
    assert all(set(e) == {"timestamp", "node_name", "event_type", "payload", "severity"} for e in debug["audit"])
    assert len(events) == len(state["audit_log"])


def test_settings_section_shows_models_and_limits_but_no_secrets():
    _, _, debug, _ = run("FS10", settings_overrides={"TASKS_MAX_ENRICH": 7})
    settings = debug["settings"]
    assert settings["models"] == {"understand": "fake-llm", "answer": "fake-llm"}
    assert settings["values"]["tasks_max_enrich"] == 7 and settings["values"]["tasks_analyzer_debug"] is True
    assert settings["values"]["taskmgmt_page_size"] == 1000
    assert not any(word in key for key in settings["values"] for word in ("key", "token", "secret", "password"))
    assert all(key.startswith(("tasks_", "taskmgmt_")) for key in settings["values"])


# ------------------------------------------------------------------ understanding (P03)


def test_understanding_section():
    _, _, debug, _ = run("FS03")
    section = debug["understanding"]
    assert section["language"]["detected"] == "en" and section["model"] == "fake-llm" and section["llm_calls"] == 1
    assert section["outcome"] == {"kind": "analytics", "message_key": None, "message_text": None,
                                  "out_of_scope_reason": None}
    [attempt] = section["attempts"]
    assert (attempt["attempt"], attempt["purpose"]) == (1, "extract")
    assert "MESSAGE" in attempt["user_prompt"] and "Maadi" in attempt["user_prompt"]
    assert attempt["llm_output"]["parse_ok"] is True and len(attempt["llm_output"]["sha256"]) == 64
    assert attempt["llm_request"]["queries"][0]["filters"][0] == {"field": "site", "op": "in", "values": ["Maadi"]}
    assert attempt["validation"] == {"issues": [], "coercions": []}
    canonical = section["canonical_request"]
    assert canonical["language"] == "en" and canonical["queries"][0]["metrics"] == ["completion_rate"]
    assert {f["origin"] for f in canonical["queries"][0]["filters"]} == {"llm", "default"}
    assert "drafts_excluded" in section["defaults_applied"]


def test_system_prompt_is_summarized_unless_asked_for():
    _, _, debug, _ = run("FS10")
    prompt = debug["understanding"]["system_prompt"]
    assert prompt["chars"] == len(build_system_prompt()) and prompt["text"] is None
    assert [s["title"] for s in prompt["sections"]] == ["ROLE", "VOCABULARY", "RULES", "OUTPUT RULES", "EXAMPLES"]
    assert sum(s["chars"] for s in prompt["sections"]) == prompt["chars"]
    _, _, with_prompt, _ = run("FS10", settings_overrides={"TASKS_ANALYZER_DEBUG_PROMPTS": True})
    assert with_prompt["understanding"]["system_prompt"]["text"] == build_system_prompt()


def test_every_llm_attempt_is_listed_with_its_purpose():
    bad = fewshot_output("FS11")
    bad = json.loads(bad.model_dump_json())
    bad["queries"][0]["filters"][0] = {"field": "priority", "op": "gt", "values": ["HIGH"]}   # op_not_allowed_for_field
    _, data, debug, graph = run("FS11", output=[bad, SHOTS["FS11"].output])
    attempts = debug["understanding"]["attempts"]
    assert [(a["attempt"], a["purpose"]) for a in attempts] == [(1, "extract"), (2, "repair")]
    assert [i["code"] for i in attempts[0]["validation"]["issues"]] == ["op_not_allowed_for_field"]
    assert attempts[1]["validation"]["issues"] == [] and "YOUR PREVIOUS JSON" in attempts[1]["user_prompt"]
    assert debug["overview"]["llm_calls"]["understand"] == 2
    assert "understanding needed 2 LLM calls" in debug["overview"]["warnings"]
    assert "the LLM's request had validation issues (see understanding.attempts)" in debug["overview"]["warnings"]
    assert data["kind"] == "analytics" and len(graph.llm_understand.calls) == 2


def test_an_unparseable_llm_answer_is_shown_as_a_failed_attempt():
    _, data, debug, _ = run("FS10", output=[None, None])
    attempts = debug["understanding"]["attempts"]
    assert [(a["purpose"], a["llm_request"]) for a in attempts] == [("extract", None), ("retry", None)]
    assert attempts[0]["llm_output"]["parse_ok"] is False and attempts[0]["validation"] is None
    assert data["kind"] == "clarification" and statuses(debug)["understand"] == "stopped"


@pytest.mark.parametrize("fs_id, kind, reason", [("FS18", "clarification", None), ("FS19", "out_of_scope", "ta.oos.write_action")])
def test_a_message_from_the_understanding_step_ends_the_pipeline_there(fs_id, kind, reason):
    state, data, debug, graph = run(fs_id)
    assert (data["kind"], data["reason"]) == (kind, reason)
    assert statuses(debug) == {"understand": "stopped", **{step: "not_reached" for step in STEPS[1:]}}
    assert {"request", "understanding"} <= set(debug) and not {"resolution", "plan", "execution", "compute", "answer"} & set(debug)
    assert debug["overview"]["finished_in"] == "tasks_analyzer.understand" and debug["overview"]["http"]["requests"] == 0
    assert debug["understanding"]["outcome"]["kind"] == kind and debug["understanding"]["canonical_request"] is None
    assert debug["timeline"][-1]["outcome"] == "stopped" and graph.transport.calls == []


def test_llm_unavailable_is_visible():
    _, data, debug, _ = run("FS10", understand_configured=False)
    assert data["kind"] == "unavailable"
    assert debug["understanding"]["attempts"] == [] and debug["understanding"]["outcome"]["kind"] == "unavailable"


def test_role_without_access_leaves_a_short_trail():
    _, data, debug, graph = run("FS10", role="HR_ADMIN")
    assert data["kind"] == "limitation" and data["reason"] == "ta.limit.role_no_access"
    assert statuses(debug) == {"understand": "stopped", **{step: "not_reached" for step in STEPS[1:]}}
    assert debug["request"]["role"]["scope"] == "none" and "understanding" not in debug
    assert debug["overview"]["llm_calls"] == {"understand": 0, "answer": 0} and graph.transport.calls == []
    assert [e["event_type"] for e in debug["audit"]][-1] == "understand.role_blocked"


# ------------------------------------------------------------------ resolution (P04)


def test_resolution_section_shows_ids_scope_and_lookups():
    _, _, debug, _ = run("FS03")
    section = debug["resolution"]
    assert section["status"] == "ok" and section["scope"]["kind"] == "all" and section["scope"]["role"] == "EMPLOYER"
    [entity] = section["entities"]
    assert (entity["kind"], entity["name"]) == ("site", "maadi") and entity["id"] and entity["count"] > 0
    site_filter = next(f for f in section["queries"][0]["filters"] if f["field"] == "site")
    assert site_filter["values"] == [entity["id"]] and site_filter["labels"] == ["maadi"] and site_filter["origin"] == "llm"
    assert section["lookups"]["directory_calls"] == 1
    assert section["lookups"]["client"]["base_url"] == "https://x/taskmgmt"
    [lookup] = section["lookups"]["http"]["requests"]
    assert (lookup["method"], lookup["path"], lookup["status"]) == ("POST", "/api/v1/tasks/board/by-site", 200)
    assert statuses(debug)["resolve"] == "ok" and "1 entity(ies) · 1 look-up request(s)" in debug["pipeline"][1]["summary"]


def test_a_resolution_question_ends_the_pipeline_at_resolve():
    state, data, debug, graph = run("FS16", output=fewshot_output("FS16", replace=("أحمد", "Ahmed")),
                                    text="overdue tasks of Ahmed")
    assert data["reason"] == "ta.clarify.which_employee"
    assert statuses(debug) == {"understand": "ok", "resolve": "stopped", **{s: "not_reached" for s in STEPS[2:]}}
    section = debug["resolution"]
    assert section["status"] == "clarify" and section["field"] == "assignee" and len(section["options"]) == 5
    assert section["scope"] is None and section["queries"] == []
    assert section["lookups"]["http"]["summary"]["requests"] == len(graph.transport.calls) >= 1
    assert not {"plan", "execution", "compute", "answer"} & set(debug)


def test_a_failed_lookup_still_shows_the_calls_that_were_made():
    transport = full_cards_transport(extra=[("POST", "/api/v1/tasks/board/by-site", (401, {"message": "no"}))])
    _, data, debug, _ = run("FS03", transport=transport)
    assert data["kind"] == "error" and data["reason"] == "ta.error.no_access"
    assert debug["resolution"]["status"] == "failed"
    [lookup] = debug["resolution"]["lookups"]["http"]["requests"]
    assert (lookup["path"], lookup["status"]) == ("/api/v1/tasks/board/by-site", 401)
    assert statuses(debug)["resolve"] == "error" and debug["error"]["exception"] == "TaskMgmtAuthError"
    assert debug["error"]["status"] == 401 and debug["error"]["path"] == "/api/v1/tasks/board/by-site"


# ------------------------------------------------------------------ plan (P05)


def test_plan_section():
    _, _, debug, _ = run("FS14")
    plan = debug["plan"]
    [query] = plan["queries"]
    assert query["strategy"] == "R5" and query["strategy_label"] == "rows" and query["site_tagging"] == "none"
    assert [call["endpoint"] for call in query["calls"]] == ["POST board/cards"]
    assert query["calls"][0]["filter"] == {"status": "ON_HOLD"}
    assert query["enrichment"]["kind"] == "activity" and query["enrichment"]["max_tasks"] == 150
    assert query["pushed_fields"] and "days_in_status" in query["residual_fields"]
    assert plan["preview"][0].startswith("Q0 R5 rows") and plan["elapsed_ms"] >= 0


def test_plan_section_of_a_multi_query_summary():
    _, _, debug, _ = run("FS09")
    plan = debug["plan"]
    assert [q["strategy"] for q in plan["queries"]] == ["R5", "R3a", "R5", "R5"]
    assert debug["overview"]["strategies"] == ["R5", "R3a", "R5", "R5"]
    assert debug["pipeline"][2]["summary"].startswith("Q0 R5 rows + Q1 R3a totals")


# ------------------------------------------------------------------ execution (P06 + P01)


@pytest.mark.parametrize("fs_id", ["FS01", "FS03", "FS09", "FS11", "FS13", "FS17"])
def test_http_requests_are_exactly_what_the_transport_received(fs_id):
    _, _, debug, graph = run(fs_id)
    traced = Counter(http_signature(entry) for entry in all_http(debug))
    received = Counter(json.dumps([c.method, c.path, c.params, c.json_body], sort_keys=True)
                       for c in graph.transport.calls)
    assert traced == received and sum(received.values()) == len(graph.transport.calls) > 0
    assert debug["overview"]["http"]["requests"] == len(graph.transport.calls)


def test_http_entries_carry_status_timing_attempts_and_a_response_summary():
    _, _, debug, _ = run("FS02")
    [entry] = debug["execution"]["http"]["requests"]
    assert entry["n"] == 1 and entry["call"] == 1
    assert (entry["method"], entry["path"]) == ("POST", "/api/v1/tasks/board/cards")
    assert entry["params"] == {"page": 0, "size": 1000} and entry["body"]["status"] == "IN_PROGRESS"
    assert (entry["attempt"], entry["max_attempts"], entry["status"], entry["error"], entry["will_retry"]) == (1, 3, 200, None, False)
    assert entry["elapsed_ms"] >= 0
    assert entry["response"]["rows"] == 269 and entry["response"]["totalElements"] == 269
    assert "url" not in entry and "headers" not in entry


def test_http_summary_by_route():
    _, _, debug, _ = run("FS13")
    summary = debug["execution"]["http"]["summary"]
    assert summary["requests"] == sum(route["requests"] for route in summary["by_route"].values())
    cards = summary["by_route"]["POST /api/v1/tasks/board/cards"]
    logs = summary["by_route"]["GET /api/v1/tasks/activity-log"]
    assert cards["requests"] == 1 and logs["requests"] > 100 and logs["statuses"] == {"200": logs["requests"]}
    assert summary["retried"] == 0 and summary["errors"] == 0


def test_logical_calls_point_at_their_http_attempts():
    _, _, debug, _ = run("FS13")
    execution = debug["execution"]
    http = {entry["n"]: entry for entry in execution["http"]["requests"]}
    cards, enrichment = execution["calls"]
    assert (cards["op"], cards["tag"], cards["cache"], cards["outcome"]) == ("cards", "base", "miss", "ok")
    assert cards["result"] == {"rows": 269, "total": 269, "incomplete": False, "duplicates": 0, "http_requests": 1}
    assert cards["http"] == [1] and http[1]["call"] == cards["seq"]
    # the per-task look-ups are grouped, not listed one by one
    assert (enrichment["op"], enrichment["tag"], enrichment["failed"]) == ("activity_log", "enrich", 0)
    assert enrichment["count"] == len(enrichment["http"]) == enrichment["seq_last"] - enrichment["seq"] + 1
    assert all(http[n]["path"] == "/api/v1/tasks/activity-log" and
               enrichment["seq"] <= http[n]["call"] <= enrichment["seq_last"] for n in enrichment["http"])
    assert execution["stats"]["logical_calls_made"] == 1 + enrichment["count"]


def test_enrichment_section():
    _, _, debug, _ = run("FS13")
    [record] = debug["execution"]["enrichment"]
    assert (record["query_index"], record["kind"]) == (0, "activity")
    assert record["candidates"] == record["checked"] == record["looked_up"] == len(record["task_ids"]) > 100
    assert record["cap"] == 150 and record["skipped_time_budget"] == 0 and record["failed"] == 0
    compute = debug["compute"]["queries"][0]["enrichment"]
    assert compute["candidates"] == record["candidates"] and compute["kind"] == "activity"


def test_the_enrichment_cap_is_visible():
    _, _, debug, _ = run("FS13", settings_overrides={"TASKS_MAX_ENRICH": 5})
    [record] = debug["execution"]["enrichment"]
    assert record["cap"] == 5 and record["checked"] == 5 and record["candidates"] > 5
    assert "enrichment_capped" in [c["code"] for c in debug["compute"]["queries"][0]["result"]["caveats"]]
    assert "caveats:" in debug["overview"]["warnings"][-1] and "enrichment_capped" in debug["overview"]["warnings"][-1]


def test_limits_and_client_configuration():
    _, _, debug, _ = run("FS02", settings_overrides={"TASKS_CONCURRENCY": 3})
    execution = debug["execution"]
    assert execution["limits"]["tasks_concurrency"] == 3 and execution["limits"]["tasks_max_rows"] == 5000
    assert execution["client"] == {
        "base_url": "https://x/taskmgmt", "language": "en", "timeout_s": 10.0, "list_timeout_s": 20.0,
        "page_size": 1000, "max_retries": 2, "backoff_s": 0,
        "authorization": {"present": True, "sent_with_bearer_prefix": False}, "read_only_routes": 13}


def test_cache_hits_are_recorded():
    twice = json.loads(fewshot_output("FS02").model_dump_json())
    twice["queries"] = [twice["queries"][0], twice["queries"][0]]
    _, data, debug, graph = run("FS02", output=twice)
    calls = debug["execution"]["calls"]
    assert [c["cache"] for c in calls] == ["miss", "hit"]
    assert calls[0]["http"] == [1] and calls[1].get("http", []) == []
    assert debug["execution"]["stats"]["cache_hits"] == 1 and debug["overview"]["logical_calls"] == {"made": 1, "cache_hits": 1}
    assert len(graph.transport.calls) == 1 and len(data["results"]) == 2


def test_retries_are_visible():
    transport = full_cards_transport(extra=[("POST", BY_STATUS, (503, {})), ("POST", BY_STATUS, "by_status_all")])
    _, data, debug, _ = run("FS10", transport=transport)
    assert data["kind"] == "analytics"
    first, second = debug["execution"]["http"]["requests"]
    assert (first["attempt"], first["status"], first["error"], first["will_retry"]) == (1, 503, "http_503", True)
    assert (second["attempt"], second["status"], second["error"], second["will_retry"]) == (2, 200, None, False)
    assert first["call"] == second["call"] == 1 and debug["execution"]["calls"][0]["http"] == [1, 2]
    assert {k: debug["overview"]["http"][k] for k in ("requests", "retried", "errors")} == {"requests": 2, "retried": 1, "errors": 1}
    assert "1 HTTP attempt(s) failed and were retried" in debug["overview"]["warnings"]


def test_a_failed_call_shows_the_error_and_stops_the_pipeline_there():
    transport = full_cards_transport(extra=[("POST", BY_STATUS, (401, {"error": {"errorMessage": "Unauthorized"}}))])
    state, data, debug, _ = run("FS10", transport=transport)
    assert (data["kind"], data["reason"], state["result"]["ok"]) == ("error", "ta.error.no_access", False)
    assert statuses(debug) == {"understand": "ok", "resolve": "ok", "plan": "ok", "execute": "error",
                               "compute": "not_reached", "answer": "not_reached"}
    [entry] = debug["execution"]["http"]["requests"]
    assert (entry["status"], entry["will_retry"], entry["response"]["error_message"]) == (401, False, "Unauthorized")
    [call] = debug["execution"]["calls"]
    assert call["outcome"] == "error" and call["error"]["type"] == "TaskMgmtAuthError" and call["error"]["status"] == 401
    error = debug["error"]
    assert (error["node"], error["step"], error["exception"], error["kind"]) == ("tasks_analyzer.run", "execute", "ExecutionError", "no_access")
    assert error["message"] == "Unauthorized"
    assert error["cause"] == {"exception": "TaskMgmtAuthError", "status": 401, "path": BY_STATUS, "message": "Unauthorized"}
    assert debug["overview"]["finished_in"] == "tasks_analyzer.run" and debug["timeline"][-1]["outcome"] == "error"
    assert debug["overview"]["ok"] is False and "answer" not in debug


def test_an_unexpected_exception_shows_where_but_not_what(monkeypatch):
    def explode(*_args, **_kwargs):
        raise ValueError("kaboom with a secret")

    monkeypatch.setattr("app.modules.tasks_analyzer.graph.plan", explode)
    _, data, debug, _ = run("FS10")
    assert data["reason"] == "ta.error.unexpected"
    error = debug["error"]
    assert (error["node"], error["exception"], error["message"], error["cause"], error["step"]) == (
        "tasks_analyzer.run", "ValueError", None, None, None)
    assert any(frame.endswith(" explode") for frame in error["where"])
    assert "secret" not in json.dumps(debug) and statuses(debug)["plan"] == "error"
    assert "plan" not in debug and "request" in debug and "resolution" in debug


# ------------------------------------------------------------------ compute (P07)


@pytest.mark.parametrize("fs_id", ["FS01", "FS02", "FS06", "FS11", "FS12", "FS13", "FS14", "FS15", "FS21"])
def test_the_funnel_ends_at_the_number_of_matching_rows(fs_id):
    _, data, debug, _ = run(fs_id)
    for query, result in zip(debug["compute"]["queries"], data["results"]):
        if "funnel" not in query:
            continue
        funnel = query["funnel"]
        assert funnel[0]["step"] == "fetched" and funnel[0]["rows"] == query["facts"]["fetched"]
        assert sum(query["facts"]["by_status"].values()) == query["facts"]["fetched"]
        assert funnel[-1]["rows"] == result["row_count_total"] == query["result"]["row_count_total"]
        assert all(a["rows"] >= b["rows"] for a, b in zip(funnel, funnel[1:]))     # every step only removes rows


def test_funnel_names_every_filter_and_window():
    _, data, debug, _ = run("FS11")
    funnel = debug["compute"]["queries"][0]["funnel"]
    steps = [(s["step"], s.get("field"), s.get("op"), s.get("values"), s.get("origin")) for s in funnel[1:]]
    assert ("filter", "priority", "in", ["URGENT"], "llm") in steps
    assert ("filter", "days_overdue", "gt", ["3"], "llm") in steps
    assert ("filter", "is_draft", "is_false", [], "default") in steps
    _, _, debug, _ = run("FS06")
    window = debug["compute"]["queries"][0]["funnel"][-1]
    assert (window["step"], window["on"], window["preset"]) == ("window", "scheduled", "this_week")
    assert window["start"] == "2026-09-26T21:00:00+00:00"        # Sunday 27 Sep 00:00 in Cairo (UTC+3), as UTC
    assert window["end"] == "2026-10-03T21:00:00+00:00"          # exclusive: Sunday 4 Oct 00:00 in Cairo
    assert window["rows"] <= debug["compute"]["queries"][0]["facts"]["fetched"]


def test_compute_section_of_a_counts_query_shows_the_servers_counts():
    _, _, debug, _ = run("FS10")
    [query] = debug["compute"]["queries"]
    base = query["counts"]["base"]
    assert base["total"] == 269 and ["OVER_DUE", 123] in base["counts"]
    assert set(query["timings_ms"]) == {"fetch", "enrich", "compute"} and "funnel" not in query
    assert query["result"]["totals"] == {"overdue_count": 123.0}
    assert query["result"]["definitions_used"] == ["overdue_api_flag", "aggregate_counts"]
    assert query["result"]["defaults_applied"] == ["open_only"] and query["result"]["data_as_of"] == FIXTURE_NOW.isoformat()
    assert (query["topic"], query["shape"], query["subject"], query["strategy"]) == ("overdue_stale", "metric", "task", "R3a")


def test_compute_section_of_a_detail_and_of_subtasks():
    _, _, debug, _ = run("FS04", output=fewshot_output("FS04", replace=("HVAC calibration", "Task with everything")),
                         text="How far along is Task with everything?")
    [query] = debug["compute"]["queries"]
    assert query["strategy"] == "R1" and query["detail"]["subtasks"] == 3 and query["detail"]["events"] > 0
    _, _, debug, _ = run("FS17")
    [query] = debug["compute"]["queries"]
    assert query["strategy"] == "R2"
    assert [s["step"] for s in query["funnel"]] == ["subtasks fetched", "subtasks of the chosen parents",
                                                    "subtask filters and window"]
    assert query["funnel"][-1]["rows"] == 1


def test_compute_summaries_carry_caveats_and_shown_counts():
    _, data, debug, _ = run("FS11")
    summary = debug["compute"]["queries"][0]["result"]
    assert summary["shown"]["rows"] == len(data["results"][0]["rows"]) and summary["row_count_total"] == 12
    assert summary["interpretation"] == data["results"][0]["interpretation"]


# ------------------------------------------------------------------ answer (P08)


def test_answer_section_when_the_llm_is_not_configured():
    _, _, debug, _ = run("FS10")
    answer = debug["answer"]
    assert (answer["source"], answer["grounding"], answer["llm_calls"], answer["model"]) == ("template", "skipped", 0, None)
    assert answer["llm_configured"] is False and answer["payload"] is None and answer["attempts"] == []
    assert answer["final_text"] == "Overdue: 123\n\nI looked at open (not completed) tasks."


def test_answer_section_shows_what_the_llm_saw_and_returned():
    good = {"response_text": "123 tasks are overdue.", "follow_ups": ["Which are the oldest?"]}
    state, _, debug, graph = run("FS10", answer_outputs=[good])
    answer = debug["answer"]
    assert (answer["source"], answer["grounding"], answer["llm_calls"], answer["model"]) == ("llm", "pass", 1, "fake-llm")
    assert answer["final_text"] == state["response_text"] == "123 tasks are overdue."
    assert answer["follow_ups"] == ["Which are the oldest?"] and answer["llm_configured"] is True
    assert answer["payload"]["results"][0]["totals"] == {"overdue_count": 123.0} and answer["payload"]["language"] == "en"
    assert json.dumps(answer["payload"], sort_keys=True, ensure_ascii=False) == graph.llm_answer.calls[0]["user_prompt"]
    assert answer["system_prompt"] == graph.llm_answer.calls[0]["system_prompt"]
    assert "Lead with how many tasks are overdue" in answer["topic_guidance"][0]
    [attempt] = answer["attempts"]
    assert attempt["accepted"] is True and attempt["bad_numbers"] == [] and attempt["error"] is None
    assert attempt["returned"] == good and attempt["cleaned_text"] == "123 tasks are overdue."
    assert "ROW-ID" not in json.dumps(answer["payload"])


def test_answer_section_shows_the_refused_text_and_why():
    bad = {"response_text": "There are 999 overdue tasks.", "follow_ups": []}
    _, _, debug, graph = run("FS10", answer_outputs=[bad, bad])
    answer = debug["answer"]
    assert (answer["source"], answer["grounding"], answer["llm_calls"], answer["bad_numbers"]) == ("template", "fallback", 2, ["999"])
    first, second = answer["attempts"]
    assert first["returned"]["response_text"] == "There are 999 overdue tasks." and first["accepted"] is False
    assert first["bad_numbers"] == ["999"] and first["retry_note"] is False
    assert second["retry_note"] is True and second["user_prompt_chars"] > first["user_prompt_chars"]
    assert answer["final_text"].startswith("Overdue: 123")
    assert any("the answer fell back to the template" in w and "999" in w for w in debug["overview"]["warnings"])
    assert statuses(debug)["answer"] == "ok" and len(graph.llm_answer.calls) == 2


def test_answer_section_when_the_llm_fails_to_parse():
    _, _, debug, _ = run("FS10", answer_outputs=[None])
    [attempt] = debug["answer"]["attempts"]
    assert attempt["returned"] is None and attempt["error"] == "parse_failed" and attempt["accepted"] is False
    assert debug["answer"]["grounding"] == "fallback" and debug["answer"]["source"] == "template"


# ------------------------------------------------------------------ safety


@pytest.mark.parametrize("fs_id", ["FS01", "FS03", "FS10", "FS13", "FS16", "FS19"])
def test_the_debug_view_never_contains_the_token_or_headers(fs_id):
    _, _, debug, _ = run(fs_id, answer_outputs=[{"response_text": "ok", "follow_ups": []}])
    text = json.dumps(debug, ensure_ascii=False)
    assert "TESTTOKEN" not in text and "Bearer " not in text
    assert '"headers"' not in text and '"Authorization"' not in text
    assert re.search(r"sk-[A-Za-z0-9_-]{20,}", text) is None


ALLOWED = {"ok", "stopped", "error", "not_reached", "skipped"}


@pytest.mark.parametrize("fs_id", sorted(SHOTS))
def test_every_few_shot_question_gives_a_consistent_json_debug_view(fs_id):
    state, data, debug, graph = run(fs_id)
    json.dumps(state["result"], ensure_ascii=False)
    assert {"overview", "pipeline", "timeline", "settings", "audit"} <= set(debug)
    pipeline = debug["pipeline"]
    assert [e["step"] for e in pipeline] == STEPS and {e["status"] for e in pipeline} <= ALLOWED
    if data["kind"] == "analytics":
        assert {e["status"] for e in pipeline} == {"ok"}
    else:
        stopped = [i for i, e in enumerate(pipeline) if e["status"] in ("stopped", "error")]
        assert len(stopped) == 1
        assert all(e["status"] == "ok" for e in pipeline[:stopped[0]])
        assert all(e["status"] == "not_reached" for e in pipeline[stopped[0] + 1:])
    assert debug["overview"]["kind"] == data["kind"] and debug["overview"]["reason"] == data["reason"]
    assert debug["overview"]["http"]["requests"] == len(graph.transport.calls)
    assert debug["overview"]["finished_in"].startswith("tasks_analyzer.")


def test_the_runner_keeps_the_debug_view_in_the_result_only():
    graph = build_test_graph(understand_outputs=[SHOTS["FS10"].output], transport=full_cards_transport(),
                             settings_overrides=DEBUG)
    delta = wrap_graph(graph.graph)(initial_state("How many tasks are overdue?"))
    assert delta["result"]["data"]["debug"]["overview"]["kind"] == "analytics"
    assert "debug" not in delta["tasks_analysis"]
    assert "request_received" not in [e.event_type for e in delta["audit_log"]]


# ------------------------------------------------------------------ the building blocks


def test_call_log_is_thread_safe_and_keeps_calls_apart():
    from app.modules.tasks_analyzer.models.plan import ApiCall
    log = CallLog("run")

    def work(i: int) -> None:
        record = log.begin(ApiCall(op="details", task_id=f"t{i}", tag="detail"))
        with log.running(record):
            log.on_http({"method": "GET", "path": "/x", "status": 200, "elapsed_ms": 1, "will_retry": False})
        record.update(outcome="ok", result={})

    threads = [threading.Thread(target=work, args=(i,)) for i in range(60)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    snapshot = log.snapshot()
    assert sorted(c["seq"] for c in snapshot["calls"]) == list(range(1, 61))
    assert sorted(e["n"] for e in snapshot["http"]["requests"]) == list(range(1, 61))
    calls = {c["seq"]: c for c in snapshot["calls"]}
    for entry in snapshot["http"]["requests"]:                       # each attempt belongs to the call that made it
        assert calls[entry["call"]]["http"] == [entry["n"]]


def test_http_listing_is_capped_but_the_summary_counts_everything():
    log = CallLog("run")
    for _ in range(MAX_HTTP_LISTED + 25):
        log.on_http({"method": "GET", "path": "/x", "status": 500, "elapsed_ms": 2, "will_retry": True})
    http = log.snapshot()["http"]
    assert len(http["requests"]) == MAX_HTTP_LISTED and http["omitted"] == 25
    assert http["summary"]["requests"] == MAX_HTTP_LISTED + 25 and http["summary"]["errors"] == MAX_HTTP_LISTED + 25


def test_summarize_http_counts_statuses_and_retries():
    entries = [
        {"method": "GET", "path": "/a", "status": 503, "elapsed_ms": 10, "will_retry": True},
        {"method": "GET", "path": "/a", "status": 200, "elapsed_ms": 30, "will_retry": False},
        {"method": "POST", "path": "/b", "status": None, "elapsed_ms": 5, "will_retry": False},
    ]
    summary = summarize_http(entries)
    assert (summary["requests"], summary["retried"], summary["errors"], summary["total_ms"]) == (3, 1, 2, 45)
    assert summary["by_route"]["GET /a"] == {"requests": 2, "retried": 1, "errors": 1, "total_ms": 40, "max_ms": 30,
                                             "statuses": {"503": 1, "200": 1}}
    assert summary["by_route"]["POST /b"]["statuses"] == {"no_response": 1}


def test_the_overdue_total_used_above_is_the_captures():
    assert load_fixture("by_status_all")["response"]["content"]["data"][1] == {"groupData": "OVER_DUE", "count": 123}


def test_settings_section_filters_secret_looking_keys_even_with_the_right_prefix():
    from types import SimpleNamespace
    from app.modules.tasks_analyzer.debug_report import settings_section
    fake = SimpleNamespace(tasks_a=1, tasks_api_key="x", taskmgmt_token="y", taskmgmt_secret_word="z",
                           tasks_password_hint="p", openai_api_key="sk-abc", other=3, taskmgmt_page_size=1000)
    section = settings_section(fake, models={"understand": "m"})
    assert section == {"models": {"understand": "m"}, "values": {"tasks_a": 1, "taskmgmt_page_size": 1000}}


# ------------------------------------------------------------------ the readable digest of the HTTP requests


def test_http_lines_are_a_readable_digest():
    _, _, debug, _ = run("FS13")
    lines = debug["execution"]["http"]["lines"]
    assert len(lines) == 2
    assert re.fullmatch(r'#1 POST /api/v1/tasks/board/cards\?page=0&size=1000 \{"excludeStatuses":\["COMPLETED"\]\} '
                        r'→ 200 · 269 rows · \d+ ms', lines[0])
    assert re.fullmatch(r"#2-#123 GET /api/v1/tasks/activity-log\?id=<task id> ×122 → 200 ×122 · \d+ ms in total", lines[1])


def test_http_lines_of_name_lookups_and_data_calls_are_separate_stages():
    _, _, debug, _ = run("FS03")
    [lookup] = debug["resolution"]["lookups"]["http"]["lines"]
    [data_call] = debug["execution"]["http"]["lines"]
    assert lookup.startswith("#1 POST /api/v1/tasks/board/by-site?page=0&size=1000 → 200 · ")
    assert data_call.startswith('#1 POST /api/v1/tasks/board/by-status {"siteIds":["')


def test_http_lines_show_retries_and_failures():
    transport = full_cards_transport(extra=[("POST", BY_STATUS, (503, {})), ("POST", BY_STATUS, "by_status_all")])
    _, _, debug, _ = run("FS10", transport=transport)
    first, second = debug["execution"]["http"]["lines"]
    assert first.endswith("attempt 1/3, retrying · http_503") and "→ 503" in first
    assert second.endswith("attempt 2/3") and "→ 200 · 6 rows" in second


def test_http_lines_are_capped():
    from app.modules.tasks_analyzer.tracing import MAX_HTTP_LINES
    log = CallLog("run")
    for i in range(MAX_HTTP_LINES + 7):
        log.on_http({"method": "POST", "path": f"/p{i}", "params": None, "body": None, "status": 200, "elapsed_ms": 1,
                     "attempt": 1, "max_attempts": 3, "will_retry": False, "error": None, "response": None})
    lines = log.snapshot()["http"]["lines"]
    assert len(lines) == MAX_HTTP_LINES + 1 and lines[-1] == "… 7 more (see requests)"
    assert lines[0] == "#1 POST /p0 → 200 · 1 ms"


# ------------------------------------------------------------------ api_calls: the one place for "which backend API was called?"


def test_api_calls_lists_name_lookups_and_data_calls_together():
    _, _, debug, graph = run("FS03")
    calls = debug["api_calls"]
    assert calls["base_url"] == "https://x/taskmgmt"
    assert [line.split(" ", 1)[0] for line in calls["lines"]] == ["[resolve]", "[execute]"]
    assert calls["lines"][0].startswith("[resolve] #1 POST /api/v1/tasks/board/by-site?page=0&size=1000 → 200")
    assert calls["lines"][1].startswith('[execute] #1 POST /api/v1/tasks/board/by-status {"siteIds":["')
    assert calls["requests"] == len(graph.transport.calls) == 2 == debug["overview"]["http"]["requests"]
    assert set(calls["by_route"]) == {"POST /api/v1/tasks/board/by-site", "POST /api/v1/tasks/board/by-status"}
    assert calls["full_detail_in"] == ["resolution.lookups.http.requests", "execution.http.requests"]


def test_api_calls_merges_route_statistics_across_stages():
    # FS16 (Latin "Ahmed"): the resolver looks employees up twice (page 0 and 1 of by-employee) and stops there
    _, _, debug, graph = run("FS16", output=fewshot_output("FS16", replace=("أحمد", "Ahmed")), text="overdue of Ahmed")
    calls = debug["api_calls"]
    route = calls["by_route"]["POST /api/v1/tasks/board/by-employee"]
    assert route["requests"] == calls["requests"] == len(graph.transport.calls) == 2
    assert route["statuses"] == {"200": 2} and len(calls["lines"]) == 2 and all(l.startswith("[resolve]") for l in calls["lines"])
    assert calls["base_url"] == "https://x/taskmgmt"          # known from the look-ups when the run stage never happened
    # a question with name look-ups AND data calls: the per-route numbers add up across both stages
    _, _, debug, _ = run("FS03")
    assert sum(r["requests"] for r in debug["api_calls"]["by_route"].values()) == debug["api_calls"]["requests"] == 2


def test_api_calls_when_no_backend_call_was_made():
    _, _, debug, graph = run("FS19")                      # a write request: out of scope, nothing is called
    assert graph.transport.calls == []
    assert debug["api_calls"] == {"base_url": None, "requests": 0, "retried": 0, "errors": 0, "total_ms": 0,
                                  "lines": [], "by_route": {},
                                  "full_detail_in": ["resolution.lookups.http.requests", "execution.http.requests"]}


def test_api_calls_shows_failures_and_retries():
    transport = full_cards_transport(extra=[("POST", BY_STATUS, (503, {})), ("POST", BY_STATUS, "by_status_all")])
    _, _, debug, _ = run("FS10", transport=transport)
    calls = debug["api_calls"]
    assert [l.startswith("[execute]") for l in calls["lines"]] == [True, True]
    assert "attempt 1/3, retrying" in calls["lines"][0] and calls["retried"] == 1 and calls["errors"] == 1
    assert calls["by_route"]["POST " + BY_STATUS]["statuses"] == {"503": 1, "200": 1}
    unauthorized = full_cards_transport(extra=[("POST", BY_STATUS, (401, {"error": {"errorMessage": "Unauthorized"}}))])
    _, data, debug, _ = run("FS10", transport=unauthorized)
    assert data["kind"] == "error" and "→ 401" in debug["api_calls"]["lines"][0]


def test_api_calls_collapses_the_per_task_lookups():
    _, _, debug, _ = run("FS13")
    lines = debug["api_calls"]["lines"]
    assert len(lines) == 2 and lines[1].startswith("[execute] #2-#123 GET /api/v1/tasks/activity-log?id=<task id> ×122")
    assert debug["api_calls"]["requests"] == 123


def test_merging_route_statistics_adds_counts_statuses_and_keeps_the_slowest():
    from app.modules.tasks_analyzer.debug_report import _merge_routes
    first = {"GET /a": {"requests": 2, "retried": 1, "errors": 1, "total_ms": 30, "max_ms": 20, "statuses": {"503": 1, "200": 1}}}
    second = {"GET /a": {"requests": 1, "retried": 0, "errors": 0, "total_ms": 5, "max_ms": 5, "statuses": {"200": 1}},
              "GET /b": {"requests": 1, "retried": 0, "errors": 1, "total_ms": 9, "max_ms": 9, "statuses": {"404": 1}}}
    merged = _merge_routes([first, second])
    assert merged["GET /a"] == {"requests": 3, "retried": 1, "errors": 1, "total_ms": 35, "max_ms": 20,
                                "statuses": {"503": 1, "200": 2}}
    assert merged["GET /b"] == second["GET /b"]
    assert first["GET /a"]["statuses"] == {"503": 1, "200": 1}      # the inputs are not changed


# ------------------------------------------------------------------ switching it on (the flags in .env)


def test_setting_only_the_prompts_flag_still_turns_the_view_on():
    # a real mistake: TASKS_ANALYZER_DEBUG_PROMPTS=true without TASKS_ANALYZER_DEBUG=true used to give `debug: null`
    _, data, _ = ask("FS10", settings_overrides={"TASKS_ANALYZER_DEBUG_PROMPTS": True})
    assert data["debug"] is not None and data["debug"]["understanding"]["system_prompt"]["text"] == build_system_prompt()
    _, plain, _ = ask("FS10", settings_overrides={"TASKS_ANALYZER_DEBUG": True})
    assert plain["debug"]["understanding"]["system_prompt"]["text"] is None      # the prompt only comes with its own flag


def test_debug_enabled_follows_either_flag():
    from types import SimpleNamespace
    from app.modules.tasks_analyzer.debug_report import debug_enabled
    assert debug_enabled(SimpleNamespace(tasks_analyzer_debug=True, tasks_analyzer_debug_prompts=False))
    assert debug_enabled(SimpleNamespace(tasks_analyzer_debug=False, tasks_analyzer_debug_prompts=True))
    assert debug_enabled(SimpleNamespace(tasks_analyzer_debug=True))
    assert not debug_enabled(SimpleNamespace(tasks_analyzer_debug=False, tasks_analyzer_debug_prompts=False))
    assert not debug_enabled(SimpleNamespace())                                   # settings without the fields: off


@pytest.mark.parametrize("lines, expected", [
    ("", False),
    ("TASKS_ANALYZER_UNDERSTAND_MODEL=gpt-4.1\n", False),
    ("TASKS_ANALYZER_DEBUG=true\n", True),
    ("TASKS_ANALYZER_DEBUG_PROMPTS=true", True),                                  # no newline at the end, as in a real .env
    ("TASKS_ANALYZER_DEBUG=false\nTASKS_ANALYZER_DEBUG_PROMPTS=false\n", False),
    ("tasks_analyzer_debug=TRUE\n", True),                                        # names and booleans are not case sensitive
])
def test_flags_are_read_from_a_dotenv_file(tmp_path, lines, expected):
    from app.core.config import Settings
    from app.modules.tasks_analyzer.debug_report import debug_enabled
    env_file = tmp_path / ".env"
    env_file.write_text(lines, encoding="utf-8")
    assert debug_enabled(Settings(_env_file=str(env_file))) is expected


def test_the_startup_log_says_whether_the_view_is_on(caplog):
    import logging
    from app.core.config import Settings
    from app.modules.tasks_analyzer.service import build_runner
    with caplog.at_level(logging.INFO, logger="app.modules.tasks_analyzer.service"):
        build_runner(Settings(_env_file=None))
        build_runner(Settings(_env_file=None, TASKS_ANALYZER_DEBUG=True))
        build_runner(Settings(_env_file=None, TASKS_ANALYZER_DEBUG_PROMPTS=True))
    off, on, prompts_only = [r.getMessage() for r in caplog.records if "debug view" in r.getMessage()]
    assert off.startswith("tasks_analyzer: debug view OFF") and "TASKS_ANALYZER_DEBUG=true" in off
    assert on.startswith("tasks_analyzer: debug view ON") and "TASKS_ANALYZER_DEBUG=True" in on
    assert prompts_only.startswith("tasks_analyzer: debug view ON") and "TASKS_ANALYZER_DEBUG_PROMPTS=True" in prompts_only
