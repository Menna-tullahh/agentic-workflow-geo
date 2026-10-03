from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.models.plan import ApiCall, Enrichment, ExecutionPlan, QueryPlan
from app.modules.tasks_analyzer.models.resolved import (
    EntityRef,
    ResolvedFilter,
    ResolvedQuery,
    ResolvedRequest,
    ResolvedWindow,
    Scope,
)
from app.modules.tasks_analyzer.models.request import UnderstandContext
from app.modules.tasks_analyzer.planning.planner import plan
from app.modules.tasks_analyzer.planning.preview import plan_preview
from app.modules.tasks_analyzer.resolution.resolver import ResolveContext, resolve
from app.modules.tasks_analyzer.semantic.definitions import Thresholds
from app.modules.tasks_analyzer.semantic.roles import scope_for
from app.modules.tasks_analyzer.understanding.canonicalizer import canonicalize
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from app.modules.tasks_analyzer.models.request import Sort

SNAPSHOT = Path(__file__).parent / "snapshots" / "plans_phase_a.json"
SITE = "6830a1b2c3d4e5f607182930"
EMPLOYEE_1, EMPLOYEE_2 = "7a11b2c3d4e5f60718293a4b", "7a22b2c3d4e5f60718293a4c"
TASK = EntityRef(kind="task", id="8b22c3d4e5f607182930a1b2", name="HVAC calibration")
SETTINGS = SimpleNamespace(tasks_use_aggregates=True, tasks_use_employee_stats=False, tasks_max_enrich=150, tasks_max_rows=5000)


# ------------------------------------------------------------------ helpers


def rf(field: str, op: str, *values: str, origin: str = "llm") -> ResolvedFilter:
    return ResolvedFilter(field=field, op=op, values=list(values), labels=list(values), origin=origin)  # type: ignore[arg-type]


def window(on: str = "scheduled", preset: str = "this_week") -> ResolvedWindow:
    return ResolvedWindow(on=on, preset=preset, start=None, end=None, label_en="", label_ar="")


def rq(**overrides) -> ResolvedQuery:
    base = dict(index=0, section=None, topic="status_progress", shape="metric", subject="task", metrics=["task_count"],
                filters=[], window=None, group_by=[], sort=None, limit=None, yes_no=False, target_task=None,
                stale_after_days=14, defaults_applied=[], caveats=[])
    base.update(overrides)
    return ResolvedQuery(**base)


def scope(kind: str = "all", site_ids: list[str] | None = None, user_id: str = "u1") -> Scope:
    return Scope(role="EMPLOYER", kind=kind, user_id=user_id, employer_id="e1",  # type: ignore[arg-type]
                 site_ids=site_ids, assignee_id=user_id if kind == "own" else None)


def make_plan(*queries: ResolvedQuery, sc: Scope | None = None, settings=SETTINGS) -> ExecutionPlan:
    request = ResolvedRequest(language="en", timezone="Africa/Cairo", now=FIXTURE_NOW, scope=sc or scope(),
                              summary_topic=None, queries=list(queries), entities=[])
    return plan(request, settings=settings)


def one(q: ResolvedQuery, **kwargs) -> QueryPlan:
    return make_plan(q, **kwargs).queries[0]


# ------------------------------------------------------------------ the pipeline for the snapshot


class StubDirectory:
    def sites(self):
        return [EntityRef(kind="site", id=SITE, name="Maadi", count=22)]

    def employees(self):
        return [EntityRef(kind="employee", id=EMPLOYEE_1, name="أحمد", count=5)]

    def profile_employees(self):
        return []

    def search_tasks(self, text):
        return [TASK, EntityRef(kind="task", id="9c33d4e5f607182930a1b2c3", name="Task with everything")]


def canonical_and_resolved(shot):
    ctx = UnderstandContext(now=FIXTURE_NOW, timezone="Africa/Cairo", locale="en-US",
                            role_scope=scope_for("EMPLOYER"), week_start="sunday")
    canonical = canonicalize(shot.output, ctx, language=shot.lang, source_text=shot.question)
    rctx = ResolveContext(now=FIXTURE_NOW, timezone="Africa/Cairo", user_id="emp-1", employer_id="emp-1",
                          role_scope=scope_for("EMPLOYER"), week_start="sunday", thresholds=Thresholds(),
                          entity_min_score=0.72)
    outcome = resolve(canonical, rctx, StubDirectory())
    assert outcome.status == "ok", (shot.id, outcome)
    return outcome.request


def fewshot_plan(shot_id: str, settings=SETTINGS) -> ExecutionPlan:
    shot = next(s for s in load_fewshots("A") if s.id == shot_id)
    return plan(canonical_and_resolved(shot), settings=settings)


# ------------------------------------------------------------------ the spec's tests


def test_strategy_detail():
    qp = one(rq(shape="detail", target_task=TASK))
    assert qp.strategy == "R1" and len(qp.calls) == 1
    assert (qp.calls[0].op, qp.calls[0].task_id, qp.calls[0].tag) == ("details", TASK.id, "detail")
    assert qp.enrichment is None and qp.site_tagging == "none"


def test_strategy_subtasks_with_target():
    qp = one(rq(subject="subtask", shape="list", target_task=TASK, filters=[rf("is_overdue", "is_true")]))
    assert qp.strategy == "R2" and [c.op for c in qp.calls] == ["details"] and qp.calls[0].task_id == TASK.id
    assert qp.enrichment is None


def test_strategy_r3a():
    qp = plan(canonical_and_resolved(next(s for s in load_fewshots("A") if s.id == "FS10")), settings=SETTINGS).queries[0]
    assert qp.strategy == "R3a" and len(qp.calls) == 1
    assert qp.calls[0].op == "counts_status" and qp.calls[0].filter == {"excludeStatuses": ["COMPLETED"]}
    assert qp.calls[0].tag == "base" and qp.residual_fields == ["is_draft"]  # case (b): the open_only default


def test_strategy_r3a_completion():
    qp = fewshot_plan("FS03").queries[0]
    assert qp.strategy == "R3a" and [c.op for c in qp.calls] == ["counts_status"]
    assert qp.calls[0].filter == {"siteIds": [SITE]} and qp.pushed_fields == ["site"]  # case (a)


def test_strategy_r3b_site():
    qp = one(rq(shape="breakdown", group_by=["site"], metrics=["task_count", "overdue_count"]))
    assert qp.strategy == "R3b" and [(c.op, c.tag) for c in qp.calls] == [("counts_site", "base"), ("counts_site", "overdue")]
    assert qp.calls[0].filter == {} and qp.calls[1].filter == {"status": "OVER_DUE"}


def test_strategy_status_breakdown_is_r5():
    qp = one(rq(shape="breakdown", group_by=["status"], metrics=["task_count", "share_pct", "overdue_count"]))
    assert qp.strategy == "R5" and [c.op for c in qp.calls] == ["cards"]  # D-9: counted from rows, never from by-status


def test_strategy_window_is_r5():
    for shape, group_by in (("metric", []), ("breakdown", ["site"])):
        qp = one(rq(shape=shape, group_by=group_by, window=window()))
        assert qp.strategy == "R5", shape
    assert "window_client_side" in qp.notes


def test_strategy_enrichment():
    qp = one(rq(shape="list", filters=[rf("is_stale", "is_true")]))
    assert qp.strategy == "R5"
    assert qp.enrichment == Enrichment(kind="activity", reasons=["is_stale"], max_tasks=150)


def test_strategy_assignment_type():
    qp = one(rq(shape="breakdown", group_by=["assignment_type"]))
    assert qp.strategy == "R5" and [(c.op, c.filter) for c in qp.calls] == [("task_list", {})]
    assert qp.site_tagging == "list_endpoint"


def test_strategy_aggregates_off():
    off = SimpleNamespace(**{**SETTINGS.__dict__, "tasks_use_aggregates": False})
    assert one(rq(metrics=["overdue_count"]), settings=off).strategy == "R5"
    assert one(rq(shape="breakdown", group_by=["site"]), settings=off).strategy == "R5"
    assert one(rq(metrics=["overdue_count"])).strategy == "R3a"  # and on by default
    assert Settings(_env_file=None).tasks_use_aggregates is True


def test_plan_snapshots_phase_a():
    shots = [s for s in load_fewshots("A") if s.id <= "FS17" and s.output.queries]
    assert [s.id for s in shots] == [f"FS{n:02d}" for n in range(1, 18)]
    actual = {}
    for shot in shots:
        actual[shot.id] = {"question": shot.question, "preview": plan_preview(plan(canonical_and_resolved(shot), settings=SETTINGS))}
    if not SNAPSHOT.exists():
        if os.environ.get("UPDATE_SNAPSHOTS") != "1":
            pytest.fail(f"{SNAPSHOT.name} is missing. Run once with UPDATE_SNAPSHOTS=1, review the file by hand, commit it.")
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(json.dumps(actual, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert {k: v["preview"] for k, v in actual.items()} == {k: v["preview"] for k, v in expected.items()}


# ------------------------------------------------------------------ extras (not in the P05 test table)


def test_r1_without_a_target_is_a_programming_error():
    with pytest.raises(ValueError):
        one(rq(shape="detail"))


def test_r2_without_target_reads_parent_tasks_and_their_details():
    q = rq(subject="subtask", shape="list", topic="overdue_stale",
           filters=[rf("is_overdue", "is_true"), rf("site", "in", SITE), rf("priority", "in", "HIGH")])
    qp = one(q)
    assert qp.strategy == "R2" and [(c.op, c.tag) for c in qp.calls] == [("cards", "base")]
    assert qp.calls[0].filter == {"priority": "HIGH", "siteIds": [SITE]}  # the parent filter: rules 1, 2, 3, 8 only
    assert qp.enrichment == Enrichment(kind="details", reasons=["subtasks"], max_tasks=150)
    assert qp.pushed_fields == ["site", "priority"] and qp.residual_fields == ["is_overdue"]


def test_r3a_cases_and_exclusions():
    # (a) no status constraint, completion_rate allowed
    assert one(rq(metrics=["completion_rate"])).strategy == "R3a"
    # (b) open only: completion_rate is NOT allowed (completed would be 0), the others are
    open_only = [rf("status_category", "in", "open")]
    assert one(rq(metrics=["overdue_rate", "open_count"], filters=open_only)).strategy == "R3a"
    assert one(rq(metrics=["completion_rate"], filters=open_only)).strategy == "R5"
    # an exact status, a window, a group, an overdue filter, a task share: not totals
    assert one(rq(filters=[rf("status", "in", "ON_HOLD")])).strategy == "R5"
    assert one(rq(window=window())).strategy == "R5"
    assert one(rq(group_by=["site"])).strategy == "R5"
    assert one(rq(filters=[rf("is_overdue", "is_true")])).strategy == "R5"
    assert one(rq(metrics=["share_pct"])).strategy == "R5"
    assert one(rq(metrics=["stale_count"])).strategy == "R5"
    # any client-side field other than the drafts default keeps it out of R3
    assert one(rq(filters=[rf("has_subtasks", "is_true")])).strategy == "R5"
    assert one(rq(filters=[rf("lead", "in", "e1")])).strategy == "R5"
    assert one(rq(filters=[rf("title", "contains", "pump")])).strategy == "R5"  # a title search is not verified on aggregates
    assert one(rq(filters=[rf("assignee", "in", EMPLOYEE_1, EMPLOYEE_2)])).strategy == "R5"  # needs a union
    assert one(rq(subject="subtask", metrics=["task_count"])).strategy == "R2"
    # these are fine
    assert one(rq(filters=[rf("priority", "in", "URGENT"), rf("site", "in", SITE)])).strategy == "R3a"
    assert one(rq(filters=[rf("assignee", "in", EMPLOYEE_1)], yes_no=True)).strategy == "R3a"
    drafts = one(rq(filters=[rf("is_draft", "is_false", origin="default")]))
    assert drafts.strategy == "R3a" and "drafts_not_excluded" in drafts.notes  # documented D-25 exception
    assert "drafts_not_excluded" not in one(rq()).notes


def test_r3b_variants():
    base = dict(shape="breakdown", subject="task")
    # priority and assignee dimensions use their own endpoint
    assert [c.op for c in one(rq(**base, group_by=["priority"], metrics=["task_count"])).calls] == ["counts_priority"]
    assert [c.op for c in one(rq(**base, group_by=["assignee"], metrics=["task_count"])).calls] == ["counts_employee"]
    # share_pct for assignees needs the distinct task total (a task with two assignees counts under both)
    shares = one(rq(**base, group_by=["assignee"], metrics=["task_count", "share_pct"]))
    assert [(c.op, c.tag) for c in shares.calls] == [("counts_employee", "base"), ("counts_status", "total")]
    assert "assignee_share_uses_distinct_total" in shares.notes
    assert [c.tag for c in one(rq(**base, group_by=["site"], metrics=["task_count", "share_pct"])).calls] == ["base"]
    # an overdue filter makes the base call OVER_DUE already: no second call, and no excludeStatuses next to it
    overdue = one(rq(**base, group_by=["priority"], metrics=["task_count", "overdue_count"],
                     filters=[rf("is_overdue", "is_true")]))
    assert [(c.tag, c.filter) for c in overdue.calls] == [("base", {"status": "OVER_DUE"})]
    # open only: the overdue call drops excludeStatuses
    open_only = one(rq(**base, group_by=["site"], metrics=["overdue_count"], filters=[rf("status_category", "in", "open")]))
    assert [(c.tag, c.filter) for c in open_only.calls] == [
        ("base", {"excludeStatuses": ["COMPLETED"]}), ("overdue", {"status": "OVER_DUE"})]
    # not R3b: another status, two dimensions, a metric it can't count, a window, subtasks
    assert one(rq(**base, group_by=["site"], filters=[rf("status", "in", "ON_HOLD")])).strategy == "R5"
    assert one(rq(**base, group_by=["site", "priority"])).strategy == "R5"
    assert one(rq(**base, group_by=["site"], metrics=["completion_rate"])).strategy == "R5"
    assert one(rq(**base, group_by=["due_date"])).strategy == "R5"
    assert one(rq(**base, group_by=["site"], filters=[rf("status_category", "in", "in_review")])).strategy == "R5"


def test_r5_rows_site_tagging_and_assignee_union():
    assert one(rq(shape="list")).site_tagging == "none"
    assert one(rq(shape="breakdown", group_by=["site", "status"])).site_tagging == "per_site"
    union = one(rq(shape="list", filters=[rf("assignee", "in", EMPLOYEE_1, EMPLOYEE_2), rf("priority", "in", "HIGH")]))
    assert [(c.op, c.tag) for c in union.calls] == [("cards", f"assignee:{EMPLOYEE_1}"), ("cards", f"assignee:{EMPLOYEE_2}")]
    assert [c.filter for c in union.calls] == [{"assigneeEmployeeId": EMPLOYEE_1, "priority": "HIGH"},
                                                {"assigneeEmployeeId": EMPLOYEE_2, "priority": "HIGH"}]
    assert "assignee_union" in union.notes and union.residual_fields == ["assignee"]


def test_r5_task_list_endpoint_pushes_nothing():
    q = rq(shape="list", filters=[rf("assignment_type", "in", "TEAM"), rf("site", "in", SITE), rf("is_overdue", "is_true")])
    qp = one(q, sc=scope("own", user_id="u1"))
    assert [(c.op, c.filter) for c in qp.calls] == [("task_list", {})]
    assert qp.site_tagging == "list_endpoint" and qp.pushed_fields == []
    assert qp.residual_fields == ["assignment_type", "site", "is_overdue"] and "scope_client_side" in qp.notes
    assert one(rq(shape="breakdown", group_by=["assignment_type", "site"])).site_tagging == "list_endpoint"


def test_enrichment_triggers():
    def reasons(**kw):
        qp = one(rq(shape="list", **kw))
        return None if qp.enrichment is None else qp.enrichment.reasons

    assert reasons() is None
    assert reasons(filters=[rf("is_stale", "is_true")]) == ["is_stale"]
    assert reasons(filters=[rf("idle_days", "gt", "5"), rf("days_in_status", "gt", "3")]) == ["idle_days", "days_in_status"]
    assert reasons(filters=[rf("completed_late", "is_true")]) == ["completed_late"]
    assert reasons(metrics=["stale_count"]) == ["stale_count"]
    assert reasons(metrics=["avg_idle_days", "on_time_rate"]) == ["avg_idle_days", "on_time_rate"]
    assert reasons(metrics=["completed_count"], window=window("completed_date", "this_week")) == ["completed_count", "completed_date"]
    assert reasons(metrics=["completed_count"]) is None  # no window: nothing to look up in the activity log
    assert reasons(window=window("last_activity", "last_week")) == ["last_activity"]
    assert reasons(window=window("due_date", "today")) is None
    assert reasons(sort=Sort(by="idle_days", direction="desc")) == ["idle_days"]
    assert reasons(sort=Sort(by="completed_at", direction="desc")) == ["completed_at"]
    assert reasons(sort=Sort(by="due_at", direction="asc")) is None
    assert reasons(filters=[rf("is_stale", "is_true")], sort=Sort(by="idle_days", direction="desc")) == ["is_stale", "idle_days"]
    capped = one(rq(shape="list", filters=[rf("is_stale", "is_true")]), settings=SimpleNamespace(**{**SETTINGS.__dict__, "tasks_max_enrich": 7}))
    assert capped.enrichment.max_tasks == 7 and capped.enrichment.order_by == "due_at_asc"


def test_completion_question_plan():
    qp = one(rq(topic="overdue_stale", metrics=["completed_late_count"], window=window("completed_date", "this_month")))
    assert qp.strategy == "R5" and qp.calls[0].filter == {"status": "COMPLETED"}
    assert "completed_only" in qp.notes and qp.enrichment.reasons == ["completed_late_count", "completed_date"]
    no_note = one(rq(shape="list", metrics=["completed_count"], filters=[rf("status", "in", "COMPLETED")]))
    assert "completed_only" not in no_note.notes  # the user already named the status


def test_a_summary_is_planned_section_by_section():
    plans = fewshot_plan("FS09")
    # status (a status breakdown, D-9), headline (totals), today (a window), in_review (a status group: not a plain total)
    assert [q.strategy for q in plans.queries] == ["R5", "R3a", "R5", "R5"]
    assert [q.query_index for q in plans.queries] == [0, 1, 2, 3]
    assert plans.queries[0].calls[0].filter == {} and plans.queries[1].calls[0].op == "counts_status"


def test_every_phase_a_fewshot_plans_without_error():
    for shot in load_fewshots("A"):
        if shot.output.queries:
            result = plan(canonical_and_resolved(shot), settings=SETTINGS)
            assert result.queries and all(q.calls for q in result.queries), shot.id


def test_cache_key():
    a = ApiCall(op="cards", filter={"siteIds": ["x"], "status": "OVER_DUE"}, tag="base")
    b = ApiCall(op="cards", filter={"status": "OVER_DUE", "siteIds": ["x"]}, tag="other tag")
    assert a.cache_key == b.cache_key == 'cards|{"siteIds": ["x"], "status": "OVER_DUE"}|'  # order and tag don't matter
    assert ApiCall(op="details", task_id="t1", tag="detail").cache_key == "details|{}|t1"
    assert ApiCall(op="counts_status", tag="base").cache_key != ApiCall(op="counts_site", tag="base").cache_key


def test_planning_is_deterministic_and_does_not_change_its_input():
    q = rq(shape="list", filters=[rf("site", "in", SITE), rf("is_stale", "is_true")])
    request = ResolvedRequest(language="en", timezone="Africa/Cairo", now=FIXTURE_NOW, scope=scope(), summary_topic=None,
                              queries=[q], entities=[])
    before = request.model_dump()
    assert plan(request, settings=SETTINGS).model_dump() == plan(request, settings=SETTINGS).model_dump()
    assert request.model_dump() == before


def test_planning_modules_are_pure():
    root = Path(__file__).resolve().parents[2] / "app" / "modules" / "tasks_analyzer" / "planning"
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for forbidden in ("TaskMgmtClient", "import requests", "transport", "datetime.now", "open(", "urlopen", "socket"):
            assert forbidden not in text, (path.name, forbidden)


# ------------------------------------------------------------------ plan_preview


def test_preview_matches_the_spec_example():
    qp = QueryPlan(
        query_index=0, strategy="R5",
        calls=[ApiCall(op="cards", filter={"excludeStatuses": ["COMPLETED"], "siteIds": ["6830a1b2c3d4e5f607182930"]}, tag="base")],
        site_tagging="none", pushed_fields=["status_category", "site"], residual_fields=["is_draft", "is_stale"],
        enrichment=Enrichment(kind="activity", reasons=["is_stale"], max_tasks=150), notes=[],
    )
    assert plan_preview(ExecutionPlan(queries=[qp])) == [
        "Q0 R5 rows · site_tagging=none · enrich=activity[is_stale] max 150",
        '  POST board/cards {"excludeStatuses":["COMPLETED"],"siteIds":["6830…"]}  [base]',
        "  client: is_draft, is_stale",
    ]


def test_preview_formats():
    plans = make_plan(
        rq(index=0, shape="detail", target_task=TASK),
        rq(index=1, shape="breakdown", group_by=["site"], metrics=["task_count", "overdue_count"]),
        rq(index=2, shape="list", filters=[rf("assignee", "in", EMPLOYEE_1, EMPLOYEE_2), rf("title", "contains", "pump pit")]),
        rq(index=3, shape="breakdown", group_by=["assignment_type"]),
    )
    lines = plan_preview(plans)
    assert lines[:2] == ["Q0 R1 detail · site_tagging=none", '  GET tasks/details {"id":"8b22…"}  [detail]']
    assert lines[2] == "Q1 R3b grouped counts · site_tagging=none"
    assert lines[3] == "  POST board/by-site {}  [base]"
    assert lines[4] == '  POST board/by-site {"status":"OVER_DUE"}  [overdue]'
    assert lines[5] == "Q2 R5 rows · site_tagging=none"
    assert lines[6] == '  POST board/cards {"assigneeEmployeeId":"7a11…","search":"pump pit"}  [assignee:' + EMPLOYEE_1 + "]"
    assert lines[8] == "  client: assignee"  # the title was pushed to the server
    assert any(line == "  GET tasks {}  [base]" for line in lines)
    assert any("site_tagging=list_endpoint" in line for line in lines)
    assert plan_preview(ExecutionPlan(queries=[])) == []
