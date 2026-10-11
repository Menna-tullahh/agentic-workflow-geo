from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.integrations.taskmgmt import TaskMgmtClient
from app.integrations.taskmgmt.transport import HttpResponse
from app.modules.tasks_analyzer.clock import FIXTURE_NOW, FixedClock
from app.modules.tasks_analyzer.execution.executor import ExecutionError, Executor
from app.modules.tasks_analyzer.models.facts import FetchResult, TaskFact
from app.modules.tasks_analyzer.models.plan import ApiCall, Enrichment, QueryPlan
from app.modules.tasks_analyzer.models.resolved import Caveat
from tests.helpers.fixtures import fixture_response, load_fixture, merged_card_pages

CARDS = ("POST", "/api/v1/tasks/board/cards")
BY_SITE = ("POST", "/api/v1/tasks/board/by-site")
BY_STATUS = ("POST", "/api/v1/tasks/board/by-status")
TASKS = ("GET", "/api/v1/tasks")
DETAILS = ("GET", "/api/v1/tasks/details")
ACTIVITY = ("GET", "/api/v1/tasks/activity-log")
EMPTY = (200, {"content": {"data": []}, "totalElements": 0, "totalPages": 0, "firstPage": True, "lastPage": True})
SETTINGS = SimpleNamespace(tasks_concurrency=8, tasks_time_budget_s=10.0, tasks_max_rows=5000, tasks_max_enrich=150,
                           tasks_max_site_calls=30)


# ------------------------------------------------------------------ helpers


def executor(client: TaskMgmtClient, *, clock=None, **settings) -> Executor:
    merged = SimpleNamespace(**{**SETTINGS.__dict__, **settings})
    return Executor(client, settings=merged, clock=clock or FixedClock(FIXTURE_NOW), timezone="Africa/Cairo")


def qplan(*calls: ApiCall, strategy: str = "R5", site_tagging: str = "none", enrichment=None, index: int = 0) -> QueryPlan:
    return QueryPlan(query_index=index, strategy=strategy, calls=list(calls), site_tagging=site_tagging,  # type: ignore[arg-type]
                     pushed_fields=[], residual_fields=[], enrichment=enrichment, notes=[])


def base_call(**flt) -> ApiCall:
    return ApiCall(op="cards", filter=flt, tag="base")


def cards_data(name: str) -> list[dict]:
    return load_fixture(name)["response"]["content"]["data"]


def fact(task_id: str, **overrides) -> TaskFact:
    base = dict(id=task_id, title=f"task {task_id}", status="IN_PROGRESS", priority="HIGH", is_overdue=False, is_draft=False,
                start_at=FIXTURE_NOW - timedelta(days=5), due_at=FIXTURE_NOW + timedelta(days=5), assignees=(), lead_id=None)
    base.update(overrides)
    return TaskFact(**base)


def fetch_result(*facts: TaskFact, index: int = 0, **extra) -> FetchResult:
    return FetchResult(query_index=index, facts=tuple(facts), **extra)


def codes(result: FetchResult) -> list[str]:
    return [c.code for c in result.caveats]


def route_by_param(fake_transport, route, param: str, value: str, response: str):
    fake_transport.add(*route, response, match=lambda params, body: params.get(param) == value)


# ------------------------------------------------------------------ the spec's tests


def test_fetch_cards_base(client, fake_transport):
    fake_transport.add(*CARDS, "cards_p0_s1000")
    result = executor(client).fetch(qplan(base_call()))
    raw = load_fixture("cards_p0_s1000")["response"]
    ids = list(dict.fromkeys(row["id"] for row in raw["content"]["data"]))  # unique, server order
    assert [f.id for f in result.facts] == ids
    assert result.base_total == raw["totalElements"]
    assert result.caveats == () and result.subtasks == () and result.detail is None and result.counts == {}
    assert len(fake_transport.calls) == 1  # one page holds everything: no re-request


def test_fetch_union_assignees(client, fake_transport):
    employee = load_fixture("cards_employee")["request"]["body"]["assigneeEmployeeId"]
    route_by_param_body = lambda value: (lambda params, body: body.get("assigneeEmployeeId") == value)
    fake_transport.add(*CARDS, "cards_employee", match=route_by_param_body(employee))
    fake_transport.add(*CARDS, "cards_search", match=route_by_param_body("someone-else"))
    plan = qplan(ApiCall(op="cards", filter={"assigneeEmployeeId": employee}, tag=f"assignee:{employee}"),
                 ApiCall(op="cards", filter={"assigneeEmployeeId": "someone-else"}, tag="assignee:someone-else"))
    result = executor(client).fetch(plan)
    first = [r["id"] for r in cards_data("cards_employee")]
    second = [r["id"] for r in cards_data("cards_search")]
    overlap = set(first) & set(second)
    assert len(overlap) == 1  # the fixtures share exactly one task
    assert [f.id for f in result.facts] == first + [i for i in second if i not in overlap]  # union, first wins, call order
    assert len({f.id for f in result.facts}) == len(result.facts) == len(first) + len(second) - 1
    assert result.base_total is None  # no single base call


def test_fetch_per_site(client, fake_transport):
    site_id = load_fixture("cards_site")["request"]["body"]["siteIds"][0]
    fake_transport.add(*BY_SITE, "by_site_all")
    fake_transport.add(*CARDS, "cards_site", match=lambda params, body: body.get("siteIds") == [site_id])
    fake_transport.add(*CARDS, EMPTY)  # every other site
    ex = executor(client)
    result = ex.fetch(qplan(base_call(), site_tagging="per_site"))
    assert ex.calls_made == 1 + 17  # one by-site lookup, then one cards call per site
    rows = cards_data("cards_site")
    assert [f.id for f in result.facts] == [r["id"] for r in rows]
    assert {(f.site_id, f.site_name) for f in result.facts} == {(site_id, "acuanix-el higaz")}
    assert "rows_incomplete" in codes(result)  # the fixture holds 20 of 101 rows for that site


def test_fetch_rows_incomplete_caveat(client, fake_transport):
    fake_transport.add(*CARDS, "cards_p0_s100")
    fake_transport.add(*CARDS, (200, merged_card_pages("cards_p0_s100", "cards_p1_s100", "cards_p2_s100")))
    result = executor(client).fetch(qplan(base_call()))
    assert result.caveats == (Caveat(code="rows_incomplete", params={"got": 216, "total": 269}),)
    assert len(result.facts) == 216 and result.base_total == 269


def test_fetch_cache_shared(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search")
    ex = executor(client)
    first = ex.fetch(qplan(base_call(search="subtask"), index=0))
    second = ex.fetch(qplan(base_call(search="subtask"), index=1))
    assert len(fake_transport.calls) == 1 and ex.calls_made == 1
    assert [f.id for f in first.facts] == [f.id for f in second.facts]
    assert (first.query_index, second.query_index) == (0, 1)


def test_fetch_auth_error(client, fake_transport):
    fake_transport.add(*CARDS, (401, {"error": {"errorMessage": "Access denied, Unauthorized request!"}}))
    with pytest.raises(ExecutionError) as exc:
        executor(client).fetch(qplan(base_call()))
    assert exc.value.kind == "no_access"


def test_enrich_activity(client, fake_transport):
    ids = [r["id"] for r in cards_data("cards_p0_s1000")[:3]]
    for task_id, name in zip(ids, ("activity_log_1", "activity_log_2", "activity_log_3")):
        route_by_param(fake_transport, ACTIVITY, "id", task_id, name)
    ex = executor(client)
    original = fetch_result(*(fact(i) for i in [*ids, "other"]))
    enriched = ex.enrich(original, ids, "activity")
    assert ex.calls_made == len(ids)
    assert [f.id for f in enriched.facts] == [*ids, "other"]  # same order
    assert all(f.enriched for f in enriched.facts[:3]) and enriched.facts[3].enriched is False
    assert all(f.last_activity_at is not None for f in enriched.facts[:3])
    assert enriched is not original and not any(f.enriched for f in original.facts)  # a NEW result
    assert enriched.caveats == ()


def test_enrich_cap_and_budget(client, fake_transport):
    class SteppingClock:
        """Every look at the clock moves it 0.1 s: the 10 s budget runs out in the middle of the submissions."""

        def __init__(self) -> None:
            self._now, self._lock = FIXTURE_NOW, threading.Lock()

        def now(self) -> datetime:
            with self._lock:
                value, self._now = self._now, self._now + timedelta(seconds=0.1)
                return value

    fake_transport.add(*ACTIVITY, "activity_log_1")
    ids = [f"t{n}" for n in range(200)]
    ex = executor(client, clock=SteppingClock(), tasks_max_enrich=150)
    result = ex.enrich(fetch_result(*(fact(i) for i in ids)), ids, "activity")
    assert "enrichment_capped" in codes(result) and "enrichment_partial" in codes(result)
    capped = next(c for c in result.caveats if c.code == "enrichment_capped")
    assert capped.params == {"checked": 150, "candidates": 200}
    partial = next(c for c in result.caveats if c.code == "enrichment_partial")
    enriched = sum(1 for f in result.facts if f.enriched)
    assert enriched == 99 and partial.params == {"failed": 150 - 99}  # skipped calls count as partial
    assert [f.id for f in result.facts] == ids and ex.calls_made == 99


def test_enrich_details_subtasks(client, fake_transport):
    details = {name: load_fixture(name)["response"]["content"]["data"] for name in ("details_0", "details_1")}
    for name, raw in details.items():
        route_by_param(fake_transport, DETAILS, "id", raw["id"], name)
    facts = [fact(raw["id"], title=raw["title"], priority=raw["priority"]) for raw in details.values()]
    ex = executor(client)
    result = ex.enrich(fetch_result(*facts), [f.id for f in facts], "details")
    expected_subtasks = sum(len(raw["subtasks"]) for raw in details.values())
    assert len(result.subtasks) == expected_subtasks and expected_subtasks == 4
    for sub in result.subtasks:
        parent = next(raw for raw in details.values() if raw["id"] == sub.parent_id)
        assert sub.parent_title == parent["title"] and sub.site_id == parent["site"]["id"]
        assert sub.site_name == parent["site"]["name"] and sub.parent_priority == parent["priority"]
    assert [s.site_name for s in result.subtasks] == ["south benedict"] + ["maadi"] * 3
    assert all(f.enriched and f.site_name for f in result.facts)  # the parents learn their site from the details


# ------------------------------------------------------------------ extras (not in the P06 test table)


def test_r1_detail_and_r2_with_target(client, fake_transport):
    raw = load_fixture("details_1")["response"]["content"]["data"]
    fake_transport.add(*DETAILS, "details_1")
    ex = executor(client)
    call = ApiCall(op="details", task_id=raw["id"], tag="detail")
    r1 = ex.fetch(qplan(call, strategy="R1"))
    assert r1.detail is not None and r1.detail.task.id == raw["id"] and r1.facts == (r1.detail.task,) and r1.subtasks == ()
    r2 = ex.fetch(qplan(call, strategy="R2", index=1))
    assert r2.subtasks == r2.detail.subtasks and len(r2.subtasks) == 3
    assert ex.calls_made == 1  # both read the same details
    assert all(s.parent_title == raw["title"] and s.site_name == "maadi" for s in r2.subtasks)


def test_counts_are_fetched_by_tag(client, fake_transport):
    fake_transport.add(*BY_STATUS, "by_status_all")
    fake_transport.add(*BY_SITE, "by_site_all")
    plan = qplan(ApiCall(op="counts_status", tag="base"), ApiCall(op="counts_site", filter={"status": "OVER_DUE"}, tag="overdue"),
                 strategy="R3b")
    result = executor(client).fetch(plan)
    assert result.facts == () and set(result.counts) == {"base", "overdue"}
    assert result.counts["base"].total == 269 and len(result.counts["overdue"].items) == 17
    assert fake_transport.calls[0].json_body in ({}, {"status": "OVER_DUE"})


def test_calls_really_run_in_parallel(fake_transport):
    arrivals = threading.Barrier(3, timeout=3)

    class Rendezvous:
        """Each call waits until three calls are in flight: deadlocks (and fails) if they run one after another."""

        def request(self, method, url, **kwargs):
            arrivals.wait()
            status, payload = fixture_response("cards_search")
            return HttpResponse(status=status, json=payload, text="")

    client = TaskMgmtClient(base_url="https://x/taskmgmt", token="t", backoff_s=0, transport=Rendezvous())
    plan = qplan(*(ApiCall(op="cards", filter={"assigneeEmployeeId": f"e{n}"}, tag=f"assignee:e{n}") for n in range(3)))
    result = executor(client, tasks_concurrency=3).fetch(plan)
    assert len(result.facts) == 12  # three identical responses, united


def test_concurrent_requests_for_one_call_make_it_once(fake_transport):
    started = []

    class Slow:
        def request(self, method, url, **kwargs):
            started.append(1)
            time.sleep(0.2)
            status, payload = fixture_response("cards_search")
            return HttpResponse(status=status, json=payload, text="")

    client = TaskMgmtClient(base_url="https://x/taskmgmt", token="t", backoff_s=0, transport=Slow())
    ex = executor(client)
    results: list[FetchResult] = []
    threads = [threading.Thread(target=lambda: results.append(ex.fetch(qplan(base_call(search="x"))))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(started) == 1 and ex.calls_made == 1 and len(results) == 4  # the others waited for the first
    assert all(len(r.facts) == 12 for r in results)


def test_rows_are_capped_in_server_order(client, fake_transport):
    fake_transport.add(*CARDS, "cards_p0_s1000")
    result = executor(client, tasks_max_rows=100).fetch(qplan(base_call()))
    ids = [row["id"] for row in cards_data("cards_p0_s1000")]
    assert [f.id for f in result.facts] == ids[:100]
    assert result.caveats == (Caveat(code="rows_capped", params={"kept": 100, "total": 269}),)
    assert result.base_total == 269  # the exact total is still reported


def test_list_endpoint_facts_know_their_site(client, fake_transport):
    for name in ("tasks_list_p0_s100", "tasks_list_p1_s100", "tasks_list_p2_s100", "tasks_list_p3_s100"):
        fake_transport.add(*TASKS, name)
    plan = qplan(ApiCall(op="task_list", tag="base"), site_tagging="list_endpoint")
    result = executor(client).fetch(plan)
    assert len(result.facts) == 269 and all(f.site_id and f.assignment_type for f in result.facts)
    assert result.base_total is None  # the list is unfiltered, so its total is not "the exact count" of anything
    assert not any(c.path.endswith("/cards") for c in fake_transport.calls)


def test_too_many_sites_fall_back_to_the_list_endpoint(client, fake_transport):
    fake_transport.add(*BY_SITE, "by_site_all")
    for name in ("tasks_list_p0_s100", "tasks_list_p1_s100", "tasks_list_p2_s100", "tasks_list_p3_s100"):
        fake_transport.add(*TASKS, name)
    result = executor(client, tasks_max_site_calls=5).fetch(qplan(base_call(), site_tagging="per_site"))
    assert "slow_site_lookup" in codes(result) and len(result.facts) == 269
    assert all(f.site_id for f in result.facts)
    assert not any(c.path.endswith("/cards") for c in fake_transport.calls)  # no per-site calls were made


def test_a_task_seen_at_two_sites_keeps_the_first(client, fake_transport):
    one_card = cards_data("cards_search")[0]
    page = lambda rows: (200, {"content": {"data": rows}, "totalElements": len(rows), "totalPages": 1,
                               "firstPage": True, "lastPage": True})
    sites = [r["groupData"] for r in load_fixture("by_site_all")["response"]["content"]["data"]][:2]
    fake_transport.add(*BY_SITE, "by_site_all")
    fake_transport.add(*CARDS, page([one_card]), match=lambda p, body: body.get("siteIds") == [sites[0]["id"]])
    fake_transport.add(*CARDS, page([one_card]), match=lambda p, body: body.get("siteIds") == [sites[1]["id"]])
    fake_transport.add(*CARDS, EMPTY)
    result = executor(client).fetch(qplan(base_call(), site_tagging="per_site"))
    assert [f.id for f in result.facts] == [one_card["id"]]
    assert result.facts[0].site_id == sites[0]["id"]


def test_per_site_keeps_the_base_filter(client, fake_transport):
    fake_transport.add(*BY_SITE, "by_site_all")
    fake_transport.add(*CARDS, EMPTY)
    executor(client).fetch(qplan(base_call(status="OVER_DUE", priority="HIGH"), site_tagging="per_site"))
    bodies = [c.json_body for c in fake_transport.calls if c.path.endswith("/cards")]
    assert len(bodies) == 17 and all(b["status"] == "OVER_DUE" and b["priority"] == "HIGH" and len(b["siteIds"]) == 1 for b in bodies)
    assert fake_transport.calls[0].json_body == {"priority": "HIGH", "status": "OVER_DUE"}  # the site lookup uses it too


def test_error_mapping(client, fake_transport):
    cases = [
        (CARDS, (403, {}), "no_access"),
        (CARDS, (500, {}), "unavailable"),
        (CARDS, (400, {"error": {"errorMessage": "bad filter"}}), "bad_request"),
        (CARDS, (404, {}), "bad_request"),
    ]
    for route, response, kind in cases:
        fake_transport._routes.clear()
        fake_transport.add(*route, response)
        with pytest.raises(ExecutionError) as exc:
            executor(client).fetch(qplan(base_call()))
        assert exc.value.kind == kind, response
    fake_transport._routes.clear()
    fake_transport.add(*DETAILS, (404, {}))
    with pytest.raises(ExecutionError) as exc:
        executor(client).fetch(qplan(ApiCall(op="details", task_id="gone", tag="detail"), strategy="R1"))
    assert (exc.value.kind, str(exc.value)) == ("bad_request", "task_not_found")


def test_errors_in_any_call_fail_the_fetch(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search", match=lambda p, body: body.get("assigneeEmployeeId") == "ok")
    fake_transport.add(*CARDS, (401, {}), match=lambda p, body: body.get("assigneeEmployeeId") == "denied")
    plan = qplan(ApiCall(op="cards", filter={"assigneeEmployeeId": "ok"}, tag="assignee:ok"),
                 ApiCall(op="cards", filter={"assigneeEmployeeId": "denied"}, tag="assignee:denied"))
    with pytest.raises(ExecutionError) as exc:
        executor(client).fetch(plan)
    assert exc.value.kind == "no_access"


def test_enrichment_failures_are_skipped_not_raised(client, fake_transport):
    route_by_param(fake_transport, ACTIVITY, "id", "good", "activity_log_1")
    fake_transport.add(*ACTIVITY, (500, {}), match=lambda params, body: params.get("id") == "broken")
    fake_transport.add(*ACTIVITY, (404, {}), match=lambda params, body: params.get("id") == "gone")
    original = fetch_result(fact("good"), fact("broken"), fact("gone"))
    result = executor(client).enrich(original, ["good", "broken", "gone"], "activity")
    assert [f.enriched for f in result.facts] == [True, False, False]
    assert result.caveats == (Caveat(code="enrichment_partial", params={"failed": 2}),)


def test_enrich_reuses_the_cache_and_ignores_unknown_ids(client, fake_transport):
    fake_transport.add(*ACTIVITY, "activity_log_1")
    ex = executor(client)
    original = fetch_result(fact("a"), fact("b"))
    once = ex.enrich(original, ["a", "a", "b", "not-in-the-result"], "activity")  # duplicates collapse
    assert ex.calls_made == 3 and [f.enriched for f in once.facts] == [True, True]
    ex.enrich(original, ["a", "b"], "activity")
    assert ex.calls_made == 3  # the same lookups are not repeated


def test_enrich_uses_the_cap_of_the_plan(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search")
    fake_transport.add(*ACTIVITY, "activity_log_1")
    ex = executor(client, tasks_max_enrich=150)
    plan = qplan(base_call(search="subtask"), enrichment=Enrichment(kind="activity", reasons=["is_stale"], max_tasks=3))
    fetched = ex.fetch(plan)
    result = ex.enrich(fetched, [f.id for f in fetched.facts], "activity")
    assert sum(1 for f in result.facts if f.enriched) == 3
    assert next(c for c in result.caveats if c.code == "enrichment_capped").params == {"checked": 3, "candidates": 12}


def test_enrich_details_keeps_existing_subtasks_and_never_duplicates(client, fake_transport):
    raw = load_fixture("details_1")["response"]["content"]["data"]
    fake_transport.add(*DETAILS, "details_1")
    ex = executor(client)
    first = ex.enrich(fetch_result(fact(raw["id"], site_id="kept", site_name="Kept")), [raw["id"]], "details")
    assert len(first.subtasks) == 3 and first.facts[0].site_id == "kept"  # a site the fact already has is not overwritten
    again = ex.enrich(first, [raw["id"]], "details")
    assert len(again.subtasks) == 3


def test_elapsed_ms_and_calls_made(client, fake_transport):
    class Ticking:
        def __init__(self) -> None:
            self.now_value = FIXTURE_NOW

        def now(self) -> datetime:
            return self.now_value

    clock = Ticking()
    fake_transport.add(*CARDS, "cards_search")
    ex = executor(client, clock=clock)
    assert ex.elapsed_ms == 0 and ex.calls_made == 0
    ex.fetch(qplan(base_call()))
    clock.now_value = FIXTURE_NOW + timedelta(milliseconds=1500)
    assert ex.elapsed_ms == 1500 and ex.calls_made == 1


def test_only_facts_leave_the_executor(client, fake_transport):
    fake_transport.add(*CARDS, "cards_p0_s1000")
    fake_transport.add(*DETAILS, "details_1")
    ex = executor(client)
    result = ex.fetch(qplan(base_call()))
    assert all(type(f) is TaskFact for f in result.facts)
    detail = ex.fetch(qplan(ApiCall(op="details", task_id="x", tag="detail"), strategy="R1")).detail
    assert type(detail.task) is TaskFact and all(type(e).__name__ == "ActivityEvent" for e in detail.events)
    for f in result.facts:
        for value in (f.start_at, f.due_at):
            assert value is None or value.utcoffset() == timedelta(0)  # aware UTC, never naive
    assert datetime.now(timezone.utc).tzinfo is not None


# ------------------------------------------------------------------ debug tracing (the optional call log)


def traced(client, **settings):
    from app.modules.tasks_analyzer.tracing import CallLog
    log = CallLog("run")
    client.observe(log.on_http)
    merged = SimpleNamespace(**{**SETTINGS.__dict__, **settings})
    return Executor(client, settings=merged, clock=FixedClock(FIXTURE_NOW), timezone="Africa/Cairo", log=log), log


def test_the_call_log_records_misses_hits_results_and_the_http_attempts(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search")
    ex, log = traced(client)
    ex.fetch(qplan(base_call(search="subtask"), index=0))
    ex.fetch(qplan(base_call(search="subtask"), index=1))
    snapshot = log.snapshot()
    first, second = snapshot["calls"]
    assert (first["seq"], first["op"], first["tag"], first["cache"], first["outcome"]) == (1, "cards", "base", "miss", "ok")
    assert first["filter"] == {"search": "subtask"} and first["result"]["rows"] == 12 and first["http"] == [1]
    assert (second["seq"], second["cache"], second["http"]) == (2, "hit", []) and "outcome" not in second
    assert snapshot["cache_hits"] == 1 and ex.calls_made == 1
    [attempt] = snapshot["http"]["requests"]
    assert attempt["call"] == 1 and attempt["body"] == {"search": "subtask"} and attempt["status"] == 200


def test_the_call_log_records_a_failed_call(client, fake_transport):
    fake_transport.add(*CARDS, (401, {"error": {"errorMessage": "Access denied"}}))
    ex, log = traced(client)
    with pytest.raises(ExecutionError):
        ex.fetch(qplan(base_call()))
    [call] = log.snapshot()["calls"]
    assert call["outcome"] == "error" and call["error"] == {
        "type": "TaskMgmtAuthError", "status": 401, "message": "Access denied"}


def test_the_call_log_records_the_enrichment(client, fake_transport):
    ids = [r["id"] for r in cards_data("cards_p0_s1000")[:3]]
    for task_id, name in zip(ids, ("activity_log_1", "activity_log_2", "activity_log_3")):
        route_by_param(fake_transport, ACTIVITY, "id", task_id, name)
    ex, log = traced(client, tasks_max_enrich=2)
    ex.enrich(fetch_result(*(fact(i) for i in ids)), ids, "activity")
    snapshot = log.snapshot()
    [record] = snapshot["enrichment"]
    assert record == {"query_index": 0, "kind": "activity", "candidates": 3, "cap": 2, "checked": 2, "looked_up": 2,
                      "skipped_time_budget": 0, "failed": 0, "task_ids": ids[:2]}
    [group] = snapshot["calls"]                                   # the look-ups are one grouped entry
    assert (group["op"], group["tag"], group["count"], group["ok"], group["failed"]) == ("activity_log", "enrich", 2, 2, 0)
    assert len(group["http"]) == 2 and len(snapshot["http"]["requests"]) == 2


def test_enrichment_failures_are_named_in_the_group(client, fake_transport):
    ok_id, bad_id = "ok-1", "bad-1"
    route_by_param(fake_transport, ACTIVITY, "id", ok_id, "activity_log_1")
    fake_transport.add(*ACTIVITY, (401, {}), match=lambda params, body: params.get("id") == bad_id)
    ex, log = traced(client)
    ex.enrich(fetch_result(fact(ok_id), fact(bad_id)), [ok_id, bad_id], "activity")
    [group] = log.snapshot()["calls"]
    assert (group["count"], group["ok"], group["failed"]) == (2, 1, 1)
    [failure] = group["failures"]
    assert failure["task_id"] == bad_id and failure["error"]["type"] == "TaskMgmtAuthError"
    assert failure["error"]["status"] == 401


def test_without_a_log_nothing_is_recorded_and_results_are_the_same(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search")
    plain = executor(client).fetch(qplan(base_call(search="subtask")))
    ex, _ = traced(client)
    with_log = ex.fetch(qplan(base_call(search="subtask")))
    assert [f.id for f in plain.facts] == [f.id for f in with_log.facts]
