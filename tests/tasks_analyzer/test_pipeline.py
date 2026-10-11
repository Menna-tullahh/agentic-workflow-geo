from __future__ import annotations

import copy
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.integrations.taskmgmt.dates import parse_api_datetime
from app.modules.tasks_analyzer.clock import FIXTURE_NOW, FixedClock
from app.modules.tasks_analyzer.compute.pipeline import run_all
from app.modules.tasks_analyzer.execution.executor import ExecutionError, Executor
from app.modules.tasks_analyzer.models.request import Sort, UnderstandContext
from app.modules.tasks_analyzer.models.resolved import (
    EntityRef,
    ResolvedFilter,
    ResolvedQuery,
    ResolvedRequest,
    ResolvedWindow,
    Scope,
)
from app.modules.tasks_analyzer.models.result import ResultSet
from app.modules.tasks_analyzer.planning.planner import plan
from app.modules.tasks_analyzer.resolution.resolver import ResolveContext, resolve
from app.modules.tasks_analyzer.semantic.definitions import Thresholds
from app.modules.tasks_analyzer.semantic.roles import scope_for
from app.modules.tasks_analyzer.semantic.time_windows import resolve_period
from app.modules.tasks_analyzer.understanding.canonicalizer import canonicalize
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from tests.helpers.fixtures import load_fixture

CAIRO = ZoneInfo("Africa/Cairo")
CARDS = ("POST", "/api/v1/tasks/board/cards")
BY_STATUS = ("POST", "/api/v1/tasks/board/by-status")
DETAILS = ("GET", "/api/v1/tasks/details")
ACTIVITY = ("GET", "/api/v1/tasks/activity-log")
SETTINGS = SimpleNamespace(tasks_concurrency=8, tasks_time_budget_s=10.0, tasks_max_rows=5000, tasks_max_enrich=150,
                           tasks_max_site_calls=30, tasks_use_aggregates=True, tasks_use_employee_stats=False,
                           tasks_due_soon_hours=48)
ALL_SCOPE = Scope(role="EMPLOYER", kind="all", user_id="e1", employer_id="e1", site_ids=None, assignee_id=None)


# ------------------------------------------------------------------ helpers


def rf(field: str, op: str, *values: str, origin: str = "llm") -> ResolvedFilter:
    return ResolvedFilter(field=field, op=op, values=list(values), labels=list(values), origin=origin)  # type: ignore[arg-type]


def window(on: str, preset: str = "this_week") -> ResolvedWindow:
    period = resolve_period(preset, now=FIXTURE_NOW, tz=CAIRO, week_start="sunday")
    return ResolvedWindow(on=on, preset=preset, start=period.start, end=period.end,
                          label_en=period.label_en, label_ar=period.label_ar)


def rq(**overrides) -> ResolvedQuery:
    base = dict(index=0, section=None, topic="status_progress", shape="list", subject="task", metrics=["task_count"],
                filters=[], window=None, group_by=[], sort=None, limit=None, yes_no=False, target_task=None,
                stale_after_days=14, defaults_applied=[], caveats=[])
    base.update(overrides)
    return ResolvedQuery(**base)


def run(client, *queries: ResolvedQuery, scope: Scope = ALL_SCOPE, settings=SETTINGS) -> tuple[list[ResultSet], Executor]:
    request = ResolvedRequest(language="en", timezone="Africa/Cairo", now=FIXTURE_NOW, scope=scope, summary_topic=None,
                              queries=[q.model_copy(update={"index": i}) for i, q in enumerate(queries)], entities=[])
    clock = FixedClock(FIXTURE_NOW)
    executor = Executor(client, settings=settings, clock=clock, timezone="Africa/Cairo")
    return run_all(request, plan(request, settings=settings), executor, settings=settings, clock=clock), executor


def card(i: int, *, status: str = "IN_PROGRESS", due: datetime | None = None, subtasks: int = 0) -> dict:
    due = due or datetime(2026, 10, 10, 9, 0) + timedelta(days=i)
    return {"id": f"t{i:03d}", "title": f"Task {i}", "priority": "MEDIUM", "status": status, "overdue": False,
            "draftFlag": False, "assignees": [], "subLocation": None, "startDateTime": "2026-09-01 09:00:00",
            "dueDateTime": due.strftime("%Y-%m-%d %H:%M:%S"), "subtaskDoneCount": 0, "subtaskTotalCount": subtasks,
            "hasSubtaskInProgress": False, "checklistDoneCount": 0, "checklistTotalCount": 0}


def page(rows: list[dict]) -> tuple[int, dict]:
    return 200, {"content": {"data": rows}, "totalElements": len(rows), "totalPages": 1, "firstPage": True, "lastPage": True}


def log(*events: tuple[str, str, dict | None]) -> tuple[int, dict]:
    rows = [{"id": f"a{n}", "taskId": "x", "actionType": action, "timestamp": at, "payload": payload or {}}
            for n, (action, at, payload) in enumerate(events)]
    return 200, {"content": {"data": rows}}


def is_overdue_subtask(raw: dict) -> bool:
    due = parse_api_datetime(raw.get("dueDateTime"), field="subtask_due", employer_tz="Africa/Cairo")
    return due is not None and due < FIXTURE_NOW and raw["status"] != "DONE"


def metric(result: ResultSet, name: str) -> float | None:
    return next(m.value for m in result.totals if m.name == name)


def codes(result: ResultSet) -> list[str]:
    return [c.code for c in result.caveats]


# ------------------------------------------------------------------ the spec's tests


def test_pipeline_enrichment_order_and_cap(client, fake_transport):
    rows = [card(i) for i in range(200)]
    fake_transport.add(*CARDS, page(rows[::-1]))  # the server lists the LATEST due first
    fake_transport.add(*ACTIVITY, log(("TASK_CREATED", "2026-08-20 10:00:00", None),
                                      ("STATUS_CHANGED", "2026-08-25 10:00:00", {"to": "IN_PROGRESS"})))
    stale = rq(shape="list", topic="overdue_stale", filters=[rf("is_stale", "is_true")])
    (result,), executor = run(client, stale)
    looked_up = {c.params["id"] for c in fake_transport.calls if c.path.endswith("/activity-log")}
    assert looked_up == {f"t{i:03d}" for i in range(150)}  # the 150 earliest-due tasks, not the first 150 served
    assert executor.calls_made == 1 + 150
    assert result.row_count_total == 150 and all(r.stale_reason == "both" for r in result.rows)  # 39 days idle AND 39 days in the status
    assert "enrichment_capped" in codes(result) and "stale_unknown" in codes(result)
    capped = next(c for c in result.caveats if c.code == "enrichment_capped")
    unknown = next(c for c in result.caveats if c.code == "stale_unknown")
    assert capped.params == {"checked": 150, "candidates": 200} and unknown.params == {"count": 50}


def test_pipeline_completed_window(client, fake_transport):
    ids = [f"t{i:03d}" for i in range(6)]
    fake_transport.add(*CARDS, page([card(i, status="COMPLETED", due=datetime(2026, 9, 20, 9, 0)) for i in range(6)]))
    this_week, last_week = "2026-09-29 10:00:00", "2026-09-22 10:00:00"
    completions = {ids[0]: this_week, ids[1]: this_week, ids[2]: this_week, ids[3]: last_week, ids[4]: last_week}
    for task_id in ids:
        response = log(("TASK_CREATED", "2026-09-01 09:00:00", None), *([("APPROVED", completions[task_id], None)] if task_id in completions else []))
        fake_transport.add(*ACTIVITY, response, match=lambda params, body, t=task_id: params.get("id") == t)
    q = rq(shape="metric", metrics=["completed_count"], window=window("completed_date", "this_week"))
    (result,), executor = run(client, q)
    # the window waits for the activity log: all 6 completed tasks are looked up, then only 3 fall inside the week
    assert sum(1 for c in fake_transport.calls if c.path.endswith("/activity-log")) == 6
    assert metric(result, "completed_count") == 3.0 and result.row_count_total == 3
    assert next(c for c in result.caveats if c.code == "completion_time_unknown").params == {"count": 1}  # t005 has no completion event
    assert fake_transport.calls[0].json_body == {"status": "COMPLETED"}  # only completed tasks are fetched
    assert "completed_at_from_activity" in result.definitions_used


# ------------------------------------------------------------------ extras (not in the P07 test table)


def test_r3a_uses_the_board_counts(client, fake_transport):
    fake_transport.add(*BY_STATUS, "by_status_all")
    q = rq(shape="metric", topic="overdue_stale", metrics=["overdue_count", "task_count"],
           filters=[rf("status_category", "in", "open", origin="default"), rf("is_draft", "is_false", origin="default")],
           defaults_applied=["open_only", "drafts_excluded"])
    (result,), executor = run(client, q)
    assert [c.json_body for c in fake_transport.calls] == [{"excludeStatuses": ["COMPLETED"]}] and executor.calls_made == 1
    assert metric(result, "overdue_count") == 123.0 and "aggregate_counts" in result.definitions_used
    assert "drafts_excluded" not in result.defaults_applied  # the board counts drafts: not claimed as excluded
    assert result.interpretation == "All tasks." and result.data_as_of == "2026-10-03T05:00:00+00:00"


def test_status_breakdown_from_rows_matches_the_fixture(client, fake_transport):
    fake_transport.add(*CARDS, "cards_p0_s1000")
    q = rq(shape="breakdown", group_by=["status"], metrics=["task_count", "share_pct", "overdue_count"],
           filters=[rf("is_draft", "is_false", origin="default")])
    (result,), _ = run(client, q)
    raw = load_fixture("cards_p0_s1000")["response"]["content"]["data"]
    rows = [r for r in raw if not r["draftFlag"]]  # this capture holds 2 draft tasks; drafts are excluded by default (D-25)
    assert len(raw) - len(rows) == 2
    expected = Counter(r["status"] for r in rows)
    assert {g.key["status"]: g.metrics[0].value for g in result.groups} == {s: float(n) for s, n in expected.items()}
    assert metric(result, "task_count") == float(len(rows)) and result.row_count_total == len(rows)
    assert sum(next(m.value for m in g.metrics if m.name == "share_pct") for g in result.groups) > 99.0
    assert "exact_statuses" in result.definitions_used and result.caveats == []


def test_every_filter_is_reapplied_to_rows_the_server_returned(client, fake_transport):
    raw = load_fixture("cards_p0_s1000")["response"]["content"]["data"]
    fake_transport.add(*CARDS, "cards_p0_s1000")  # the fake ignores the server filter and returns all 269 rows
    q = rq(shape="list", metrics=["task_count"], filters=[rf("priority", "in", "URGENT"), rf("status", "in", "ON_HOLD")], limit=50)
    (result,), _ = run(client, q)
    expected = [r for r in raw if r["priority"] == "URGENT" and r["status"] == "ON_HOLD"]
    assert result.row_count_total == len(expected) and {r.id for r in result.rows} == {r["id"] for r in expected}
    assert all(r.priority == "URGENT" and r.status == "ON_HOLD" for r in result.rows)


def test_overdue_listing_from_the_overdue_flag(client, fake_transport):
    raw = load_fixture("cards_p0_s1000")["response"]["content"]["data"]
    fake_transport.add(*CARDS, "cards_p0_s1000")
    q = rq(shape="list", topic="overdue_stale", filters=[rf("is_overdue", "is_true")], limit=5,
           sort=Sort(by="days_overdue", direction="desc"))
    (result,), _ = run(client, q)
    overdue = [r for r in raw if r["overdue"]]
    assert result.row_count_total == len(overdue) and len(result.rows) == 5
    days = [r.days_overdue for r in result.rows]
    assert days == sorted(days, reverse=True) and all(d is not None for d in days)


def test_r1_detail(client, fake_transport):
    raw = load_fixture("details_1")["response"]["content"]["data"]
    fake_transport.add(*DETAILS, "details_1")
    q = rq(shape="detail", target_task=EntityRef(kind="task", id=raw["id"], name=raw["title"]),
           filters=[rf("status_category", "in", "open", origin="default")], defaults_applied=["open_only"])
    (result,), _ = run(client, q)
    assert result.shape == "detail" and result.detail.task.id == raw["id"] and len(result.detail.subtasks) == 3
    assert result.interpretation == f'Task "{raw["title"]}"'  # the filters of a detail question are not applied


def test_r2_named_task_returns_its_subtasks(client, fake_transport):
    raw = load_fixture("details_1")["response"]["content"]["data"]
    fake_transport.add(*DETAILS, "details_1")
    q = rq(subject="subtask", topic="overdue_stale", shape="list", target_task=EntityRef(kind="task", id=raw["id"], name=raw["title"]),
           filters=[rf("is_overdue", "is_true"), rf("status_category", "in", "open", origin="default")])
    (result,), _ = run(client, q)
    overdue = [s for s in raw["subtasks"] if is_overdue_subtask(s)]
    assert result.subject == "subtask" and result.row_count_total == len(overdue) == len(result.subtask_rows) > 0
    assert all(r.is_overdue and r.parent_title == raw["title"] for r in result.subtask_rows)


def test_r2_without_a_named_task_looks_at_the_parents_with_subtasks(client, fake_transport):
    cards = load_fixture("cards_search")["response"]["content"]["data"]
    fake_transport.add(*CARDS, "cards_search")
    template = load_fixture("details_1")["response"]["content"]["data"]
    parents = [c for c in cards if c["subtaskTotalCount"] > 0]
    assert 0 < len(parents) < len(cards)  # some tasks have no subtasks and must not be looked up
    for parent in parents:
        payload = copy.deepcopy(template)
        payload["id"], payload["title"] = parent["id"], parent["title"]
        for sub in payload["subtasks"]:
            sub["id"] = f"{parent['id']}-{sub['id']}"
        fake_transport.add(*DETAILS, (200, {"content": {"data": payload}}), match=lambda params, body, p=parent["id"]: params.get("id") == p)
    q = rq(subject="subtask", topic="overdue_stale", shape="list", filters=[rf("is_overdue", "is_true")])
    (result,), executor = run(client, q)
    looked_up = {c.params["id"] for c in fake_transport.calls if c.path.endswith("/tasks/details")}
    assert looked_up == {p["id"] for p in parents}
    per_parent = sum(1 for s in template["subtasks"] if is_overdue_subtask(s))
    assert result.row_count_total == per_parent * len(parents)
    assert {r.parent_title for r in result.subtask_rows} <= {p["title"] for p in parents}


def test_subtask_title_filter_does_not_filter_the_parents(client, fake_transport):
    fake_transport.add(*CARDS, page([card(1, subtasks=2), card(2, subtasks=2)]))
    template = load_fixture("details_1")["response"]["content"]["data"]
    for task_id, wanted in (("t001", "Wire the pump"), ("t002", "Paint")):
        payload = copy.deepcopy(template)
        payload["id"], payload["title"] = task_id, f"Parent {task_id}"  # neither parent title contains the search word
        payload["subtasks"] = [{**payload["subtasks"][0], "id": f"{task_id}-s", "title": wanted, "status": "IN_PROGRESS"}]
        fake_transport.add(*DETAILS, (200, {"content": {"data": payload}}), match=lambda params, body, t=task_id: params.get("id") == t)
    q = rq(subject="subtask", topic="overdue_stale", shape="list", filters=[rf("title", "contains", "pump")])
    (result,), _ = run(client, q)
    assert fake_transport.calls[0].json_body in ({}, None)  # the title was NOT pushed to the parent call (decision 2026-10-03)
    assert [r.title for r in result.subtask_rows] == ["Wire the pump"]  # it filtered the SUBTASK titles
    assert sum(1 for c in fake_transport.calls if c.path.endswith("/tasks/details")) == 2  # both parents were looked up


def test_enrichment_failures_become_a_caveat_not_an_error(client, fake_transport):
    fake_transport.add(*CARDS, page([card(i) for i in range(4)]))
    stale_log = log(("TASK_CREATED", "2026-08-20 10:00:00", None), ("STATUS_CHANGED", "2026-08-25 10:00:00", {"to": "IN_PROGRESS"}))
    fake_transport.add(*ACTIVITY, stale_log, match=lambda params, body: params["id"] in ("t000", "t001"))
    fake_transport.add(*ACTIVITY, (500, {}), match=lambda params, body: params["id"] in ("t002", "t003"))
    q = rq(shape="list", topic="overdue_stale", filters=[rf("is_stale", "is_true")])
    (result,), _ = run(client, q)
    assert result.row_count_total == 2
    assert next(c for c in result.caveats if c.code == "enrichment_partial").params == {"failed": 2}
    assert next(c for c in result.caveats if c.code == "stale_unknown").params == {"count": 2}


def test_queries_share_one_cache(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search")
    first = rq(shape="list", metrics=["task_count"])
    second = rq(shape="list", metrics=["task_count"], limit=3)  # a different question over the same base call
    results, executor = run(client, first, second)
    assert sum(1 for c in fake_transport.calls if c.path.endswith("/cards")) == 1  # the same call is made once
    assert [r.query_index for r in results] == [0, 1] and metric(results[1], "task_count") == 12.0
    assert results[0].row_count_total == 12 and len(results[1].rows) == 3


def test_window_scheduled_is_applied_client_side(client, fake_transport):
    in_week = datetime(2026, 9, 30, 9, 0)
    rows = [card(1, due=in_week), card(2, due=datetime(2026, 9, 1, 9, 0))]
    rows[1]["startDateTime"] = "2026-08-20 09:00:00"  # ended long before this week
    fake_transport.add(*CARDS, page(rows))
    q = rq(shape="list", window=window("scheduled", "this_week"))
    (result,), _ = run(client, q)
    assert [r.id for r in result.rows] == ["t001"] and "scheduled_overlap" in result.definitions_used


def test_scope_and_language_reach_the_result(client, fake_transport):
    fake_transport.add(*CARDS, page([card(1)]))
    supervisor = Scope(role="SITE_SUPERVISOR", kind="sites", user_id="u", employer_id="e", site_ids=["s1"], assignee_id=None)
    (result,), _ = run(client, rq(shape="list"), scope=supervisor)
    assert result.interpretation == "Tasks at your sites." and fake_transport.calls[0].json_body == {"siteIds": ["s1"]}


# ------------------------------------------------------------------ the whole chain: few-shot → canonical → resolved → plan → result


class StubDirectory:
    def sites(self):
        return [EntityRef(kind="site", id="6830a1b2c3d4e5f607182930", name="Maadi", count=22)]

    def employees(self):
        return [EntityRef(kind="employee", id="7a11b2c3d4e5f60718293a4b", name="أحمد", count=5)]

    def profile_employees(self):
        return []

    def search_tasks(self, text):
        return [EntityRef(kind="task", id="8b22c3d4e5f607182930a1b2", name="HVAC calibration")]


def fewshot_results(shot_id: str, client):
    shot = next(s for s in load_fewshots("A") if s.id == shot_id)
    ctx = UnderstandContext(now=FIXTURE_NOW, timezone="Africa/Cairo", locale="en-US", role_scope=scope_for("EMPLOYER"), week_start="sunday")
    canonical = canonicalize(shot.output, ctx, language=shot.lang, source_text=shot.question)
    rctx = ResolveContext(now=FIXTURE_NOW, timezone="Africa/Cairo", user_id="e1", employer_id="e1", role_scope=scope_for("EMPLOYER"),
                          week_start="sunday", thresholds=Thresholds(), entity_min_score=0.72)
    resolved = resolve(canonical, rctx, StubDirectory()).request
    clock = FixedClock(FIXTURE_NOW)
    executor = Executor(client, settings=SETTINGS, clock=clock, timezone="Africa/Cairo")
    return run_all(resolved, plan(resolved, settings=SETTINGS), executor, settings=SETTINGS, clock=clock), resolved


def test_summary_chain_fs09(client, fake_transport):
    fake_transport.add(*CARDS, "cards_p0_s1000")  # every row call gets all 269 rows: the client-side filters decide
    fake_transport.add(*BY_STATUS, "by_status_all")
    results, resolved = fewshot_results("FS09", client)
    raw = load_fixture("cards_p0_s1000")["response"]["content"]["data"]
    assert [r.section for r in results] == ["status", "headline", "today", "in_review"]
    by_status = {g.key["status"]: g.metrics[0].value for g in results[0].groups}
    assert by_status == {s: float(n) for s, n in Counter(r["status"] for r in raw if not r["draftFlag"]).items()}  # rows: no drafts
    headline = {m.name: m.value for m in results[1].totals}
    # the board's own counts (R3a) include the 2 drafts: the documented D-25 exception, and the answer must not claim otherwise
    assert headline["task_count"] == 269.0 and headline["overdue_count"] == 123.0 and "aggregate_counts" in results[1].definitions_used
    assert "drafts_excluded" not in results[1].defaults_applied and "drafts_excluded" in results[0].defaults_applied
    in_review = [r for r in raw if r["status"] in ("DONE_PENDING", "PENDING_VERIFICATION", "PENDING_APPROVAL")]
    assert metric(results[3], "task_count") == float(len(in_review))  # the server returned everything; the filter did the work
    assert resolved.language == "ar"  # FS09 is an Arabic question: labels and sentences come out in Arabic
    assert all(r.interpretation for r in results)
    assert results[2].interpretation == "جميع المهام، المجدولة اليوم (3 أكتوبر)"
    assert results[0].groups[0].label["status"] in ("لم تبدأ", "قيد التنفيذ", "معلقة", "مكتملة", "بانتظار رد العميل",
                                                      "بانتظار التحقق", "بانتظار الموافقة")


def test_overdue_few_shot_chain_fs11(client, fake_transport):
    fake_transport.add(*CARDS, "cards_p0_s1000")
    (result,), resolved = fewshot_results("FS11", client)
    raw = load_fixture("cards_p0_s1000")["response"]["content"]["data"]
    ctx_days = lambda r: (FIXTURE_NOW.astimezone(CAIRO).date() - parse_api_datetime(r["dueDateTime"], field="due", employer_tz="Africa/Cairo").astimezone(CAIRO).date()).days
    expected = [r for r in raw if r["priority"] == "URGENT" and r["overdue"] and ctx_days(r) > 3 and r["status"] != "COMPLETED"]
    assert expected  # the fixture has urgent tasks more than 3 days late
    assert result.row_count_total == len(expected) and len(result.rows) == min(10, len(expected))  # the default limit is 10
    assert {r.id for r in result.rows} <= {r["id"] for r in expected}
    assert all(r.days_overdue > 3 and r.priority == "URGENT" for r in result.rows)
    days = [r.days_overdue for r in result.rows]
    assert days == sorted(days, reverse=True)
    # "overdue" was implied by "more than 3 days late" (a default filter), so it is not part of the sentence
    assert result.interpretation == "All tasks, urgent, more than 3 days overdue."


# ------------------------------------------------------------------ debug tracing (the optional `trace` list)


def run_traced(client, *queries: ResolvedQuery, scope: Scope = ALL_SCOPE):
    request = ResolvedRequest(language="en", timezone="Africa/Cairo", now=FIXTURE_NOW, scope=scope, summary_topic=None,
                              queries=[q.model_copy(update={"index": i}) for i, q in enumerate(queries)], entities=[])
    clock = FixedClock(FIXTURE_NOW)
    executor = Executor(client, settings=SETTINGS, clock=clock, timezone="Africa/Cairo")
    trace: list[dict] = []
    results = run_all(request, plan(request, settings=SETTINGS), executor, settings=SETTINGS, clock=clock, trace=trace)
    return results, trace


def test_trace_funnel_counts_the_rows_left_after_each_filter(client, fake_transport):
    rows = [card(0, status="IN_PROGRESS"), card(1, status="ON_HOLD"), card(2, status="IN_PROGRESS"), card(3, status="COMPLETED")]
    fake_transport.add(*CARDS, page(rows))
    q = rq(shape="metric", filters=[rf("status", "in", "IN_PROGRESS"), rf("priority", "in", "LOW", origin="default")])
    results, trace = run_traced(client, q)
    [record] = trace
    assert record["query_index"] == 0 and record["strategy"] == "R5"
    assert record["facts"] == {"fetched": 4, "by_status": {"IN_PROGRESS": 2, "ON_HOLD": 1, "COMPLETED": 1}}
    assert [(s["step"], s.get("field"), s["rows"]) for s in record["funnel"]] == [
        ("fetched", None, 4), ("filter", "status", 2), ("filter", "priority", 0)]
    assert record["funnel"][2]["origin"] == "default" and record["funnel"][-1]["rows"] == results[0].row_count_total == 0
    assert set(record["timings_ms"]) == {"fetch", "enrich", "compute"}


def test_trace_funnel_has_a_window_step(client, fake_transport):
    fake_transport.add(*CARDS, page([card(0, due=datetime(2026, 10, 1, 9, 0)), card(1, due=datetime(2026, 12, 1, 9, 0))]))
    q = rq(window=window("due_date", "this_week"))
    results, trace = run_traced(client, q)
    last = trace[0]["funnel"][-1]
    assert (last["step"], last["on"], last["preset"], last["rows"]) == ("window", "due_date", "this_week", 1)
    assert results[0].row_count_total == 1


def test_a_trace_changes_nothing_about_the_results(client, fake_transport):
    fake_transport.add(*CARDS, page([card(i) for i in range(5)]))
    q = rq(filters=[rf("status", "in", "IN_PROGRESS")])
    plain, _ = run(client, q)
    traced_results, trace = run_traced(client, q)
    assert [r.model_dump() for r in plain] == [r.model_dump() for r in traced_results] and len(trace) == 1


def test_trace_of_counts_and_failures(client, fake_transport):
    fake_transport.add(*BY_STATUS, "by_status_all")
    _, trace = run_traced(client, rq(shape="metric", metrics=["overdue_count"]))
    assert trace[0]["strategy"] == "R3a" and trace[0]["counts"]["base"]["total"] == 269
    assert "funnel" not in trace[0]
    fake_transport._routes.clear()
    fake_transport.add(*CARDS, (401, {}))
    request = ResolvedRequest(language="en", timezone="Africa/Cairo", now=FIXTURE_NOW, scope=ALL_SCOPE, summary_topic=None,
                              queries=[rq(index=0)], entities=[])
    clock = FixedClock(FIXTURE_NOW)
    failing: list[dict] = []
    with pytest.raises(ExecutionError):
        run_all(request, plan(request, settings=SETTINGS), Executor(client, settings=SETTINGS, clock=clock,
                                                                   timezone="Africa/Cairo"),
                settings=SETTINGS, clock=clock, trace=failing)
    assert failing == [{"query_index": 0, "strategy": "R5"}]      # the query that failed still left its trace
