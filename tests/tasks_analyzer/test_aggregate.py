from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.integrations.taskmgmt.client import CountItem, CountsResult
from app.integrations.taskmgmt.dates import parse_api_datetime
from app.integrations.taskmgmt.dto import TaskCard, TaskDetails
from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.compute.aggregate import (
    build_detail_result,
    build_result,
    build_result_from_counts,
    build_subtask_result,
    compute_metric,
    group_items,
)
from app.modules.tasks_analyzer.compute.derive import DeriveContext, derive, derive_all, derive_subtask
from app.modules.tasks_analyzer.execution.normalize import detail_from_details, fact_from_card
from app.modules.tasks_analyzer.models.facts import FetchResult, PersonRef, SubtaskFact, TaskFact
from app.modules.tasks_analyzer.models.request import Sort
from app.modules.tasks_analyzer.models.resolved import Caveat, EntityRef, ResolvedFilter, ResolvedQuery, Scope
from app.modules.tasks_analyzer.semantic.definitions import Thresholds
from tests.helpers.fixtures import load_fixture

CAIRO = ZoneInfo("Africa/Cairo")
NOW = FIXTURE_NOW
CTX = DeriveContext(now=NOW, tz=CAIRO, thresholds=Thresholds(), stale_after_days=14)
EMPTY_FETCH = FetchResult(query_index=0, facts=())


def tf(**overrides) -> TaskFact:
    base = dict(id="t1", title="Task", status="IN_PROGRESS", priority="HIGH", is_overdue=False, is_draft=False,
                start_at=NOW - timedelta(days=10), due_at=NOW + timedelta(days=5), assignees=(), lead_id=None)
    base.update(overrides)
    return TaskFact(**base)


def dts(*facts: TaskFact):
    return derive_all(list(facts), CTX)


def rq(**overrides) -> ResolvedQuery:
    base = dict(index=0, section=None, topic="status_progress", shape="metric", subject="task", metrics=["task_count"],
                filters=[], window=None, group_by=[], sort=None, limit=None, yes_no=False, target_task=None,
                stale_after_days=14, defaults_applied=[], caveats=[])
    base.update(overrides)
    return ResolvedQuery(**base)


def build(q: ResolvedQuery, *facts: TaskFact, lang: str = "en", fetch: FetchResult = EMPTY_FETCH):
    return build_result(q, dts(*facts), fetch=fetch, ctx=CTX, lang=lang)


def metric(result, name: str, scope: str = "totals"):
    return next(m for m in getattr(result, scope) if m.name == name)


def counts_from(fixture: str, *, total: int | None = None) -> CountsResult:
    rows = load_fixture(fixture)["response"]["content"]["data"]
    items = []
    for row in rows:
        group = row["groupData"]
        key, text = (group, group) if isinstance(group, str) else (group["id"], group["name"])
        items.append(CountItem(key=key, label=text, count=row["count"]))
    content = load_fixture(fixture)["response"]["content"]
    return CountsResult(items=items, total=content.get("total") if total is None else total)


# ------------------------------------------------------------------ the spec's tests


def test_metric_rates_and_none():
    four = dts(tf(id="1", status="COMPLETED"), tf(id="2"), tf(id="3"), tf(id="4"))
    assert compute_metric("completion_rate", four).value == 25.0
    no_open = dts(tf(id="1", status="COMPLETED"), tf(id="2", status="COMPLETED"))
    assert compute_metric("overdue_rate", no_open).value is None  # nothing open: no rate
    assert compute_metric("completion_rate", []).value is None and compute_metric("task_count", []).value == 0.0


def test_group_status_exact_with_overlay():
    raw = load_fixture("cards_p0_s1000")["response"]["content"]["data"]
    facts = [fact_from_card(TaskCard.model_validate(r), tz="Africa/Cairo") for r in raw]
    q = rq(shape="breakdown", group_by=["status"], metrics=["task_count", "share_pct", "overdue_count"])
    result = build_result(q, derive_all(facts, CTX), fetch=EMPTY_FETCH, ctx=CTX, lang="en")
    by_status = {g.key["status"]: g for g in result.groups}
    expected = Counter(r["status"] for r in raw)
    assert sum(m.value for g in result.groups for m in g.metrics if m.name == "task_count") == len(raw)
    assert {s: g.metrics[0].value for s, g in by_status.items()} == {s: float(n) for s, n in expected.items()}
    overdue = Counter(r["status"] for r in raw if r["overdue"])
    for status, group in by_status.items():
        assert next(m for m in group.metrics if m.name == "overdue_count").value == float(overdue.get(status, 0)), status
    # exact statuses: nothing is folded into IN_PROGRESS
    assert "PENDING_VERIFICATION" in by_status and "AWAITING_CLIENT_RESPONSE" in by_status
    assert by_status["IN_PROGRESS"].metrics[0].value == float(expected["IN_PROGRESS"])
    assert metric(result, "task_count").value == float(len(raw)) and metric(result, "overdue_count").value == float(sum(overdue.values()))


def test_group_assignee_multi():
    team = tf(id="team", assignees=(PersonRef("a", "Ann"), PersonRef("b", "Bob"), PersonRef("c", "Cy")))
    solo = tf(id="solo", assignees=(PersonRef("a", "Ann"),))
    q = rq(shape="breakdown", group_by=["assignee"], metrics=["task_count", "share_pct"])
    result = build(q, team, solo)
    groups = {g.key["assignee"]: g for g in result.groups}
    assert set(groups) == {"a", "b", "c"}  # the 3-assignee task appears in 3 groups
    assert [m.value for m in groups["a"].metrics] == [2.0, 100.0]  # share = items / the 2 DISTINCT tasks
    assert [m.value for m in groups["b"].metrics] == [1.0, 50.0]
    assert groups["a"].label == {"assignee": "Ann"} and result.row_count_total == 2
    assert metric(result, "task_count").value == 2.0  # the total is distinct tasks, not 4 group memberships


def test_group_order_natural():
    statuses = ["COMPLETED", "ON_HOLD", "NOT_STARTED", "IN_PROGRESS"]
    result = build(rq(shape="breakdown", group_by=["status"], metrics=["task_count"]),
                   *(tf(id=s, status=s) for s in statuses))
    assert [g.key["status"] for g in result.groups] == ["NOT_STARTED", "IN_PROGRESS", "ON_HOLD", "COMPLETED"]
    priorities = ["LOW", "URGENT", "MEDIUM", "HIGH"]
    by_priority = build(rq(shape="breakdown", group_by=["priority"], metrics=["task_count"]),
                        *(tf(id=p, priority=p) for p in priorities))
    assert [g.key["priority"] for g in by_priority.groups] == ["URGENT", "HIGH", "MEDIUM", "LOW"]


def test_rows_sort_limit():
    facts = [tf(id=f"t{n}", title=f"Task {n}", is_overdue=True, due_at=NOW - timedelta(days=n)) for n in range(1, 9)]
    q = rq(shape="list", sort=Sort(by="days_overdue", direction="desc"), limit=5)
    result = build(q, *facts)
    assert [r.days_overdue for r in result.rows] == [8, 7, 6, 5, 4]
    assert result.row_count_total == 8 and len(result.rows) == 5  # the total keeps the full count


def test_yes_no():
    q = rq(shape="metric", metrics=["task_count"], yes_no=True)
    assert build(q).yes_no is False
    assert build(q, tf()).yes_no is True
    assert build(rq(shape="metric", metrics=["task_count"]), tf()).yes_no is None  # only when asked
    overdue = rq(shape="metric", metrics=["overdue_count"], yes_no=True)
    assert build(overdue, tf()).yes_no is False and build(overdue, tf(is_overdue=True)).yes_no is True


def test_counts_r3a():
    base = counts_from("by_status_all")
    q = rq(metrics=["task_count", "open_count", "completion_rate", "overdue_count", "overdue_rate"])
    result = build_result_from_counts(q, FetchResult(0, (), counts={"base": base}), lang="en")
    values = {m.name: m.value for m in result.totals}
    assert values["task_count"] == 269 and values["overdue_count"] == 123 and values["completion_rate"] == 53.9
    assert values["open_count"] == 269 - 145 and values["overdue_rate"] == round(123 / 124 * 100, 1)
    assert result.row_count_total == 269 and result.groups == [] and result.rows == []
    assert "aggregate_counts" in result.definitions_used


def test_counts_r3b_site_share():
    q = rq(shape="breakdown", group_by=["site"], metrics=["task_count", "share_pct", "overdue_count"])
    fetch = FetchResult(0, (), counts={"base": counts_from("by_site_all"), "overdue": counts_from("by_site_over_due")})
    result = build_result_from_counts(q, fetch, lang="en")
    base_rows = load_fixture("by_site_all")["response"]["content"]["data"]
    overdue_rows = {r["groupData"]["id"]: r["count"] for r in load_fixture("by_site_over_due")["response"]["content"]["data"]}
    assert result.group_count_total == len(base_rows) == 17
    for group in result.groups:
        site_id = group.key["site"]
        expected = next(r["count"] for r in base_rows if r["groupData"]["id"] == site_id)
        assert metric(group, "task_count", "metrics").value == float(expected)
        assert metric(group, "overdue_count", "metrics").value == float(overdue_rows.get(site_id, 0))
    assert abs(sum(metric(g, "share_pct", "metrics").value for g in result.groups) - 100) < 1.0  # shares sum to ~100
    assert result.groups[0].metrics[0].value >= result.groups[-1].metrics[0].value  # biggest first (natural order)


def test_detail_result():
    raw = load_fixture("details_1")["response"]["content"]["data"]
    detail = detail_from_details(TaskDetails.model_validate(raw), tz="Africa/Cairo")
    q = rq(shape="detail", target_task=EntityRef(kind="task", id=raw["id"], name=raw["title"]))
    result = build_detail_result(q, FetchResult(0, (detail.task,), detail=detail), CTX, "en")
    assert result.shape == "detail" and result.detail is not None
    assert len(result.detail.subtasks) == 3 and {s.status for s in result.detail.subtasks} == {"ON_HOLD"}
    changes = [a for a in raw["activityLog"] if a["actionType"] == "STATUS_CHANGED"]
    last = parse_api_datetime(changes[-1]["timestamp"], field="activity", employer_tz="Africa/Cairo")
    assert result.detail.status_since == last.astimezone(CAIRO).strftime("%Y-%m-%dT%H:%M")
    assert result.detail.task.id == raw["id"] and result.detail.subtasks_total == 3
    assert result.row_count_total == 1


# ------------------------------------------------------------------ extras (not in the P07 test table)


@pytest.mark.parametrize("name,facts,expected", [
    ("task_count", [tf(), tf(id="2")], 2.0),
    ("open_count", [tf(), tf(id="2", status="COMPLETED")], 1.0),
    ("overdue_count", [tf(is_overdue=True), tf(id="2")], 1.0),
    ("overdue_rate", [tf(is_overdue=True), tf(id="2"), tf(id="3"), tf(id="4", status="COMPLETED")], 33.3),
    ("avg_days_overdue", [tf(is_overdue=True, due_at=NOW - timedelta(days=2)), tf(id="2", is_overdue=True, due_at=NOW - timedelta(days=5))], 3.5),
    ("max_days_overdue", [tf(is_overdue=True, due_at=NOW - timedelta(days=2)), tf(id="2", is_overdue=True, due_at=NOW - timedelta(days=5))], 5.0),
    ("avg_progress_pct", [tf(subtasks_done=1, subtasks_total=2), tf(id="2", subtasks_done=1, subtasks_total=4), tf(id="3")], 37.5),
    ("subtask_completion_rate", [tf(subtasks_done=1, subtasks_total=2), tf(id="2", subtasks_done=3, subtasks_total=6)], 50.0),
    ("due_soon_count", [tf(due_at=NOW + timedelta(hours=5)), tf(id="2")], 1.0),
    ("late_start_count", [tf(status="NOT_STARTED", start_at=NOW - timedelta(hours=1)), tf(id="2")], 1.0),
    ("completed_count", [tf(status="COMPLETED"), tf(id="2", status="COMPLETED"), tf(id="3")], 2.0),
])
def test_metric_formulas(name, facts, expected):
    assert compute_metric(name, dts(*facts)).value == expected


def test_metrics_that_need_the_activity_log():
    old = dict(enriched=True, last_activity_at=NOW - timedelta(days=20), status_since=NOW - timedelta(days=20))
    fresh = dict(enriched=True, last_activity_at=NOW - timedelta(days=2), status_since=NOW - timedelta(days=4))
    items = dts(tf(id="a", **old), tf(id="b", **fresh), tf(id="c"))  # c: not enriched
    assert compute_metric("stale_count", items).value == 1.0  # only True counts
    assert compute_metric("avg_idle_days", items).value == 11.0 and compute_metric("max_idle_days", items).value == 20.0
    assert compute_metric("avg_days_in_status", items).value == 12.0
    assert compute_metric("avg_idle_days", dts(tf())).value is None  # nothing known: no average
    done = dict(status="COMPLETED", due_at=NOW - timedelta(days=5))
    completions = dts(tf(id="1", completed_at=NOW - timedelta(days=9), **done),   # on time
                      tf(id="2", completed_at=NOW - timedelta(days=1), **done),   # late
                      tf(id="3", completed_at=None, **done))                      # unknown
    assert compute_metric("completed_late_count", completions).value == 1.0
    assert compute_metric("on_time_rate", completions).value == 50.0  # (2 known - 1 late) / 2 known
    assert compute_metric("on_time_rate", dts(tf(id="3", completed_at=None, **done))).value is None
    assert compute_metric("share_pct", completions, distinct_total=6).value == 50.0
    assert compute_metric("share_pct", completions).value is None  # a share needs a total
    assert compute_metric("nonsense", completions).value is None


def test_status_breakdown_always_carries_the_overlay():
    q = rq(shape="breakdown", group_by=["status"], metrics=["share_pct"])
    result = build(q, tf(id="a", status="ON_HOLD", is_overdue=True, due_at=NOW - timedelta(days=1)), tf(id="b", status="ON_HOLD"))
    assert {m.name for m in result.totals} == {"task_count", "overdue_count"}
    group = result.groups[0]
    assert [m.name for m in group.metrics] == ["share_pct", "task_count", "overdue_count"]
    assert (metric(group, "task_count", "metrics").value, metric(group, "overdue_count", "metrics").value) == (2.0, 1.0)


def test_group_by_other_dimensions():
    items = dts(tf(id="1", site_id="s1", site_name="Maadi", status="ON_HOLD"), tf(id="2", site_id="s1", site_name="Maadi"),
                tf(id="3"), tf(id="4", assignment_type="TEAM"))
    keys = lambda dims: [(k, l) for k, l, _ in group_items(items, dims, "en")]
    assert keys(["site"]) == [({"site": "s1"}, {"site": "Maadi"}), ({"site": "unknown"}, {"site": "unknown"})]
    assert keys(["site"])[1][1] == {"site": "unknown"} and group_items(items, ["site"], "ar")[1][1] == {"site": "غير معروف"}
    sites_status = group_items(items, ["site", "status"], "en")  # two dimensions: the cartesian key
    assert [k for k, _, _ in sites_status] == [{"site": "s1", "status": "ON_HOLD"}, {"site": "s1", "status": "IN_PROGRESS"},
                                               {"site": "unknown", "status": "IN_PROGRESS"}]
    assert [len(members) for _, _, members in sites_status] == [1, 1, 2]
    assert [k["assignment_type"] for k, _, _ in group_items(items, ["assignment_type"], "en")] == ["unknown", "TEAM"]
    unassigned = group_items(items, ["assignee"], "en")
    assert unassigned[0][0] == {"assignee": "unassigned"} and unassigned[0][1] == {"assignee": "unassigned"}
    assert group_items(items, ["assignee"], "ar")[0][1] == {"assignee": "غير مسند"}
    assert group_items(items, ["status_category"], "en")[0][1] == {"status_category": "Paused"}
    assert group_items(items, ["nonsense"], "en") == []


def test_overdue_bucket_dimension_skips_tasks_that_are_not_overdue():
    facts = [tf(id="a", is_overdue=True, due_at=NOW - timedelta(days=1)), tf(id="b", is_overdue=True, due_at=NOW - timedelta(days=10)),
             tf(id="c", is_overdue=True, due_at=NOW - timedelta(days=3)), tf(id="fine")]
    result = build(rq(shape="breakdown", group_by=["overdue_bucket"], metrics=["task_count"]), *facts)
    assert [g.key["overdue_bucket"] for g in result.groups] == ["0-1d", "2-3d", ">7d"]  # by band; "fine" has none


def test_due_date_dimension_order():
    q = rq(shape="breakdown", group_by=["due_date"], metrics=["task_count"])
    result = build(q, tf(id="1", due_at=NOW + timedelta(days=3)), tf(id="2", due_at=None), tf(id="3", due_at=NOW + timedelta(days=1)))
    assert [g.key["due_date"] for g in result.groups] == ["2026-10-04", "2026-10-06", "unknown"]  # ascending, unknown last


def test_group_sort_limit_and_none_last():
    facts = [tf(id=f"{p}{n}", priority=p) for p, count in (("LOW", 3), ("HIGH", 1), ("MEDIUM", 2)) for n in range(count)]
    q = rq(shape="breakdown", group_by=["priority"], metrics=["task_count"], sort=Sort(by="task_count", direction="desc"))
    assert [g.key["priority"] for g in build(q, *facts).groups] == ["LOW", "MEDIUM", "HIGH"]
    asc = rq(shape="breakdown", group_by=["priority"], metrics=["task_count"], sort=Sort(by="task_count", direction="asc"))
    assert [g.key["priority"] for g in build(asc, *facts).groups] == ["HIGH", "MEDIUM", "LOW"]
    limited = build(rq(shape="breakdown", group_by=["priority"], metrics=["task_count"], limit=2,
                       sort=Sort(by="task_count", direction="desc")), *facts)
    assert [g.key["priority"] for g in limited.groups] == ["LOW", "MEDIUM"] and limited.group_count_total == 3
    # a group whose metric is unknown goes last, whatever the direction
    stale = dict(enriched=True, last_activity_at=NOW - timedelta(days=30), status_since=NOW - timedelta(days=30))
    mixed = [tf(id="k1", priority="HIGH", **stale), tf(id="k2", priority="LOW")]
    by_idle = rq(shape="breakdown", group_by=["priority"], metrics=["task_count", "avg_idle_days"],
                 sort=Sort(by="avg_idle_days", direction="desc"))
    assert [g.key["priority"] for g in build(by_idle, *mixed).groups] == ["HIGH", "LOW"]
    by_idle_asc = rq(shape="breakdown", group_by=["priority"], metrics=["task_count", "avg_idle_days"],
                     sort=Sort(by="avg_idle_days", direction="asc"))
    assert [g.key["priority"] for g in build(by_idle_asc, *mixed).groups] == ["HIGH", "LOW"]
    # sorting by a metric that is not shown still works
    hidden = rq(shape="breakdown", group_by=["priority"], metrics=["overdue_count"], sort=Sort(by="task_count", direction="desc"))
    assert [g.key["priority"] for g in build(hidden, *facts).groups] == ["LOW", "MEDIUM", "HIGH"]
    assert [m.name for m in build(hidden, *facts).groups[0].metrics] == ["overdue_count"]


def test_rows_default_order_ties_none_last_and_formats():
    a = tf(id="a", title="Beta", due_at=NOW + timedelta(days=2), priority="LOW")
    b = tf(id="b", title="alpha", due_at=NOW + timedelta(days=2), priority="URGENT")  # same due as a: title breaks the tie
    c = tf(id="c", title="Gamma", due_at=NOW + timedelta(days=1), priority=None)
    d = tf(id="d", title="Delta", due_at=None, priority="HIGH")
    default = build(rq(shape="list"), a, b, c, d)
    assert [r.id for r in default.rows] == ["c", "b", "a", "d"]  # due ascending, ties by title, no due date last
    desc = build(rq(shape="list", sort=Sort(by="due_at", direction="desc")), a, b, c, d)
    assert [r.id for r in desc.rows] == ["b", "a", "c", "d"]  # the tie-break keeps alpha before Beta even when descending
    by_priority = build(rq(shape="list", sort=Sort(by="priority", direction="asc")), a, b, c, d)
    assert [r.id for r in by_priority.rows] == ["b", "d", "a", "c"]  # URGENT, HIGH, LOW; no priority last
    by_title = build(rq(shape="list", sort=Sort(by="title", direction="asc")), a, b, c, d)
    assert [r.title for r in by_title.rows] == ["alpha", "Beta", "Delta", "Gamma"]
    row = default.rows[0]
    assert row.due_at == (NOW + timedelta(days=1)).astimezone(CAIRO).strftime("%Y-%m-%dT%H:%M") == "2026-10-04T08:00"
    assert (row.status_label, row.priority_label, row.priority) == ("In progress", None, None)
    assert default.rows[1].priority_label == "Urgent"
    arabic = build(rq(shape="list"), b, lang="ar").rows[0]
    assert (arabic.status_label, arabic.priority_label) == ("قيد التنفيذ", "عاجلة")


def test_row_fields():
    task = tf(id="r", title="Pump", status="COMPLETED", site_name="Maadi", assignees=(PersonRef("a", "Ann"), PersonRef("l", "Lee", True)),
              lead_id="l", due_at=NOW - timedelta(days=5), completed_at=NOW - timedelta(days=1), enriched=True,
              last_activity_at=NOW - timedelta(days=1), status_since=NOW - timedelta(days=1))
    row = build(rq(shape="list"), task).rows[0]
    assert (row.id, row.site_name, row.assignees, row.lead_name) == ("r", "Maadi", ["Ann", "Lee"], "Lee")
    assert row.completed_late is True and row.completed_at == (NOW - timedelta(days=1)).astimezone(CAIRO).strftime("%Y-%m-%dT%H:%M")
    assert (row.idle_days, row.days_in_status, row.progress_pct) == (1, 1, 100.0)
    nobody = build(rq(shape="list"), tf()).rows[0]
    assert nobody.lead_name is None and nobody.assignees == [] and nobody.completed_at is None


def test_caveats_are_merged_once_per_code():
    q = rq(shape="metric", metrics=["stale_count"], caveats=[Caveat(code="site_name_duplicated", params={"name": "x", "count": 2})])
    fetch = FetchResult(0, (), caveats=(Caveat(code="rows_incomplete", params={"got": 1, "total": 2}),
                                        Caveat(code="site_name_duplicated", params={"name": "other", "count": 9})))
    result = build(q, tf(), tf(id="2"), fetch=fetch)  # two open tasks that were never enriched
    codes = [c.code for c in result.caveats]
    assert codes == ["site_name_duplicated", "rows_incomplete", "stale_unknown"]  # each code once, resolution first
    assert next(c for c in result.caveats if c.code == "site_name_duplicated").params["name"] == "x"
    assert next(c for c in result.caveats if c.code == "stale_unknown").params == {"count": 2}
    done = dict(status="COMPLETED")
    unknown = build(rq(metrics=["on_time_rate"]), tf(id="1", completed_at=None, **done), tf(id="2", **done))
    assert next(c for c in unknown.caveats if c.code == "completion_time_unknown").params == {"count": 2}
    assert build(rq(metrics=["task_count"]), tf(**done)).caveats == []  # not asked: no caveat


def test_result_metadata():
    q = rq(shape="breakdown", group_by=["status"], metrics=["task_count"], defaults_applied=["drafts_excluded", "open_only"],
           section="status", topic="status_progress")
    scope = Scope(role="EMPLOYER", kind="all", user_id="u", employer_id="e", site_ids=None, assignee_id=None)
    result = build_result(q, dts(tf()), fetch=EMPTY_FETCH, ctx=CTX, lang="en", scope=scope, as_of=NOW)
    assert (result.query_index, result.section, result.topic, result.shape, result.subject) == (0, "status", "status_progress", "breakdown", "task")
    assert result.defaults_applied == ["drafts_excluded", "open_only"]
    assert result.data_as_of == "2026-10-03T05:00:00+00:00" and result.interpretation == "All tasks."
    assert "exact_statuses" in result.definitions_used and "drafts_excluded" in result.definitions_used
    assert build(q, tf()).interpretation == "" and build(q, tf()).data_as_of == "2026-10-03T05:00:00+00:00"  # as_of falls back to ctx.now


def test_counts_group_details():
    base = CountsResult(items=[CountItem("e1", "Ann", 5), CountItem("e2", "Bob", 3)], total=None)
    total = CountsResult(items=[], total=6)  # a task with 2 assignees: 8 memberships, 6 distinct tasks
    overdue = CountsResult(items=[CountItem("e1", "Ann", 2)], total=None)
    q = rq(shape="breakdown", group_by=["assignee"], metrics=["task_count", "share_pct", "overdue_count"],
           sort=Sort(by="overdue_count", direction="desc"))
    result = build_result_from_counts(q, FetchResult(0, (), counts={"base": base, "overdue": overdue, "total": total}), lang="en")
    ann, bob = result.groups
    assert (ann.key, ann.label) == ({"assignee": "e1"}, {"assignee": "Ann"})
    assert [m.value for m in ann.metrics] == [5.0, 83.3, 2.0]  # 5 / 6 distinct tasks
    assert [m.value for m in bob.metrics] == [3.0, 50.0, 0.0]  # no overdue entry: 0
    assert (metric(result, "task_count").value, metric(result, "overdue_count").value) == (6.0, 2.0)
    assert result.row_count_total == 6
    # when the base call is already the overdue one, its counts ARE the overdue counts
    only_overdue = build_result_from_counts(rq(shape="breakdown", group_by=["site"], metrics=["overdue_count"]),
                                            FetchResult(0, (), counts={"base": CountsResult([CountItem("s1", "Maadi", 4)], None)}), lang="en")
    assert only_overdue.groups[0].metrics[0].value == 4.0
    priorities = CountsResult(items=[CountItem("URGENT", "URGENT", 2), CountItem("LOW", "LOW", 7)], total=None)
    by_priority = build_result_from_counts(rq(shape="breakdown", group_by=["priority"], metrics=["task_count"], limit=1),
                                           FetchResult(0, (), counts={"base": priorities}), lang="ar")
    assert by_priority.groups[0].label == {"priority": "عاجلة"} and by_priority.group_count_total == 2  # natural order: urgent first
    with pytest.raises(ValueError):
        build_result_from_counts(q, FetchResult(0, ()), lang="en")


def test_counts_do_not_claim_that_drafts_are_excluded():
    q = rq(metrics=["task_count"], defaults_applied=["open_only", "drafts_excluded"])
    result = build_result_from_counts(q, FetchResult(0, (), counts={"base": CountsResult([], 5)}), lang="en")
    assert result.defaults_applied == ["open_only"] and "drafts_excluded" not in result.definitions_used  # the board counts drafts
    assert result.definitions_used[-1] == "aggregate_counts"
    unknown_total = build_result_from_counts(rq(metrics=["task_count", "overdue_rate"]),
                                             FetchResult(0, (), counts={"base": CountsResult([CountItem("OVER_DUE", "OVER_DUE", 2)], None)}), lang="en")
    assert metric(unknown_total, "task_count").value == 2.0 and metric(unknown_total, "overdue_rate").value == 100.0


def subtask(sid: str, **kw) -> SubtaskFact:
    base = dict(id=sid, parent_id="p1", parent_title="Parent", title=f"Sub {sid}", status="IN_PROGRESS",
                due_at=NOW + timedelta(days=1), assignee=None, site_id="s1", site_name="Maadi", parent_priority="HIGH")
    base.update(kw)
    return SubtaskFact(**base)


def test_subtask_results():
    subs = [derive_subtask(s, CTX) for s in (
        subtask("a", status="DONE", due_at=NOW - timedelta(days=9), assignee=PersonRef("p", "Pat")),
        subtask("b", due_at=NOW - timedelta(days=4), assignee=PersonRef("p", "Pat")),
        subtask("c", due_at=NOW - timedelta(days=2), parent_id="p2", parent_title="Other"),
        subtask("d", due_at=None))]
    metric_q = rq(subject="subtask", shape="metric", metrics=["task_count", "overdue_count"], topic="overdue_stale")
    totals = build_subtask_result(metric_q, subs, fetch=EMPTY_FETCH, ctx=CTX, lang="en")
    assert [m.value for m in totals.totals] == [4.0, 2.0] and totals.subject == "subtask" and totals.rows == []
    listing = build_subtask_result(rq(subject="subtask", shape="list", sort=Sort(by="days_overdue", direction="desc"), limit=2),
                                   [s for s in subs if s.is_overdue], fetch=EMPTY_FETCH, ctx=CTX, lang="en")
    assert [r.id for r in listing.subtask_rows] == ["b", "c"] and listing.row_count_total == 2
    assert listing.subtask_rows[0].parent_title == "Parent" and listing.subtask_rows[0].assignee == "Pat"
    assert listing.subtask_rows[0].is_overdue is True and listing.subtask_rows[0].days_overdue == 4
    assert listing.subtask_rows[0].status_label == "In progress"
    by_status = build_subtask_result(rq(subject="subtask", shape="breakdown", group_by=["subtask_status"],
                                        metrics=["task_count", "share_pct"]), subs, fetch=EMPTY_FETCH, ctx=CTX, lang="en")
    assert {g.key["subtask_status"]: [m.value for m in g.metrics] for g in by_status.groups} == {
        "IN_PROGRESS": [3.0, 75.0], "DONE": [1.0, 25.0]}
    by_parent = build_subtask_result(rq(subject="subtask", shape="breakdown", group_by=["parent_task"], metrics=["task_count"]),
                                     subs, fetch=EMPTY_FETCH, ctx=CTX, lang="en")
    assert {g.label["parent_task"]: g.metrics[0].value for g in by_parent.groups} == {"Parent": 3.0, "Other": 1.0}
    by_person = build_subtask_result(rq(subject="subtask", shape="breakdown", group_by=["assignee"], metrics=["task_count"]),
                                     subs, fetch=EMPTY_FETCH, ctx=CTX, lang="en")
    assert {g.key["assignee"] for g in by_person.groups} == {"p", "unassigned"}
    default_order = build_subtask_result(rq(subject="subtask", shape="list"), subs, fetch=EMPTY_FETCH, ctx=CTX, lang="en")
    assert [r.id for r in default_order.subtask_rows] == ["a", "b", "c", "d"]  # due ascending, no due date last


def test_detail_result_totals_and_ordering():
    raw = load_fixture("details_5")["response"]["content"]["data"]
    detail = detail_from_details(TaskDetails.model_validate(raw), tz="Africa/Cairo")
    q = rq(shape="detail", topic="overdue_stale", target_task=EntityRef(kind="task", id=raw["id"], name=raw["title"]))
    result = build_detail_result(q, FetchResult(0, (detail.task,), detail=detail), CTX, "ar")
    values = {m.name: (m.value, m.unit) for m in result.totals}
    assert values["checklist_total"] == (2.0, "count") and values["subtasks_total"] == (1.0, "count")
    assert values["progress_pct"][1] == "pct" and values["days_overdue"] == (None, "days")  # a completed task is not overdue
    assert result.detail.task.status_label == "مكتملة" and result.detail.activity_count == detail.task.activity_count
    assert result.detail.last_activity_at is not None and result.detail.description == raw["description"]
    assert result.interpretation == ""  # no scope given
    with pytest.raises(ValueError):
        build_detail_result(q, EMPTY_FETCH, CTX, "en")
