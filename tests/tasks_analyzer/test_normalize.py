from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.integrations.taskmgmt.dto import Activity, TaskCard, TaskDetails, TaskListRow
from app.modules.tasks_analyzer.execution.normalize import (
    detail_from_details,
    enrich_fact,
    events_from_activity,
    fact_from_card,
    fact_from_list_row,
    subtasks_from_details,
    with_site,
)
from app.modules.tasks_analyzer.models.facts import PersonRef, TaskFact
from app.modules.tasks_analyzer.semantic.definitions import ActivityEvent
from tests.helpers.fixtures import load_fixture

TZ = "Africa/Cairo"
CAIRO = ZoneInfo(TZ)


def data(name: str):
    return load_fixture(name)["response"]["content"]["data"]


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def local_to_utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=CAIRO).astimezone(timezone.utc)


def is_aware_utc(value: datetime | None) -> bool:
    return value is not None and value.utcoffset() == timedelta(0)


def base_fact(**overrides) -> TaskFact:
    base = dict(id="t1", title="T", status="IN_PROGRESS", priority="HIGH", is_overdue=False, is_draft=False,
                start_at=utc(2026, 8, 1, 6), due_at=utc(2026, 8, 20, 6), assignees=(), lead_id=None)
    base.update(overrides)
    return TaskFact(**base)


def event(action: str, at: datetime, **payload) -> ActivityEvent:
    return ActivityEvent(action_type=action, at=at, payload=payload)


# ------------------------------------------------------------------ the spec's tests


def test_fact_from_card_dates():
    cards = data("cards_p0_s1000")
    assert len(cards) >= 200
    for raw in cards:
        fact = fact_from_card(TaskCard.model_validate(raw), tz=TZ)
        if raw["dueDateTime"]:
            assert is_aware_utc(fact.due_at)
            assert fact.due_at == local_to_utc(raw["dueDateTime"]), raw["dueDateTime"]  # read as Cairo local time
        if raw["startDateTime"]:
            assert fact.start_at == local_to_utc(raw["startDateTime"])
    # spot check, written out by hand: Cairo is UTC+3 in summer
    card = TaskCard.model_validate({**cards[0], "dueDateTime": "2026-08-11 01:14:22"})
    assert fact_from_card(card, tz=TZ).due_at == utc(2026, 8, 10, 22, 14, 22)


def test_fact_from_list_row_site():
    rows = data("tasks_list_p0_s100")["content"]
    for raw in rows:
        fact = fact_from_list_row(TaskListRow.model_validate(raw), tz=TZ)
        assert fact.site_id == raw["site"]["id"] and fact.site_name == raw["site"]["name"]
        assert fact.assignment_type == raw["assignmentType"] and fact.assignment_type in ("INDIVIDUAL", "TEAM")
        # arrays have 5 to 7 parts: the API drops zero seconds [y, m, d, h, mi] and adds nanoseconds when it has them
        y, mo, d, h, mi, sec, nanos = ([*raw["dueDateTime"], 0, 0])[:7]
        expected = datetime(y, mo, d, h, mi, sec, nanos // 1000, tzinfo=CAIRO).astimezone(timezone.utc)
        assert fact.due_at == expected  # dates from arrays
        assert fact.lead_id == raw["leadEmployeeId"]


def test_detail_checklist_counts():
    details = TaskDetails.model_validate(data("details_5"))
    fact = detail_from_details(details, tz=TZ)
    assert fact.task.checklist_total == 2 and fact.task.checklist_done == 0  # 1 pre-start + 1 completion item
    assert len(fact.subtasks) == 1 and fact.task.enriched is True
    override = next(e for e in fact.events if e.action_type == "COMPLETED_BY_OVERRIDE")
    assert fact.task.completed_at == override.at
    assert abs((fact.task.completed_at - fact.approved_at).total_seconds()) < 2  # same moment, two sources
    assert fact.approved_at == utc(2026, 8, 14, 19, 55, 54, 988000)


def test_enrich_fact_counted_actions():
    rows = [Activity.model_validate(r) for r in data("activity_log_3")]
    events = events_from_activity(rows, tz=TZ)
    fact = enrich_fact(base_fact(), events, approved_at=None)
    last_change = local_to_utc("2026-08-27 17:57:50")  # the last STATUS_CHANGED; CLIENT_PIN_SENT came after it
    assert fact.last_activity_at == last_change and fact.status_since == last_change  # D-20: PIN events don't count
    assert fact.created_at == local_to_utc("2026-08-26 20:25:41")
    assert fact.activity_count == 2  # the two STATUS_CHANGED events; TASK_CREATED and CLIENT_PIN_* are not counted
    assert fact.enriched is True and fact.completed_at is None  # not COMPLETED


# ------------------------------------------------------------------ extras (not in the P06 test table)


def test_card_fields():
    raw = next(c for c in data("cards_p0_s1000") if any(a["lead"] for a in c["assignees"]))
    fact = fact_from_card(TaskCard.model_validate(raw), tz=TZ)
    leads = [a["id"] for a in raw["assignees"] if a["lead"]]
    assert fact.lead_id == leads[0]  # a card has no leadEmployeeId: the first assignee flagged as lead
    assert fact.assignees == tuple(PersonRef(a["id"], a["name"] or "", a["lead"]) for a in raw["assignees"])
    assert (fact.id, fact.title, fact.status, fact.priority) == (raw["id"], raw["title"], raw["status"], raw["priority"])
    assert fact.is_overdue is raw["overdue"] and fact.is_draft is raw["draftFlag"]
    assert (fact.subtasks_done, fact.subtasks_total) == (raw["subtaskDoneCount"], raw["subtaskTotalCount"])
    assert (fact.checklist_done, fact.checklist_total) == (raw["checklistDoneCount"], raw["checklistTotalCount"])
    assert fact.site_id is None and fact.site_name is None and fact.assignment_type is None  # cards know neither
    assert fact.enriched is False and fact.last_activity_at is None
    nobody = fact_from_card(TaskCard.model_validate({**raw, "assignees": []}), tz=TZ)
    assert nobody.assignees == () and nobody.lead_id is None
    nameless = fact_from_card(TaskCard.model_validate({**raw, "assignees": [{"id": "x", "name": None}]}), tz=TZ)
    assert nameless.assignees == (PersonRef("x", "", False),)


def test_every_fact_date_is_aware_utc():
    for raw in data("cards_p0_s1000"):
        fact = fact_from_card(TaskCard.model_validate(raw), tz=TZ)
        assert is_aware_utc(fact.start_at) and is_aware_utc(fact.due_at)
    for raw in data("tasks_list_p0_s1000")["content"]:
        fact = fact_from_list_row(TaskListRow.model_validate(raw), tz=TZ)
        assert is_aware_utc(fact.start_at) and is_aware_utc(fact.due_at)
    for name in ("details_0", "details_1", "details_2", "details_3", "details_4", "details_5"):
        detail = detail_from_details(TaskDetails.model_validate(data(name)), tz=TZ)
        for value in (detail.task.start_at, detail.task.due_at, detail.task.created_at, detail.task.last_activity_at,
                      detail.task.status_since, detail.task.completed_at, detail.approved_at,
                      *(s.due_at for s in detail.subtasks), *(e.at for e in detail.events)):
            assert value is None or is_aware_utc(value), name


def test_missing_and_bad_dates_become_none():
    raw = {**data("cards_p0_s1000")[0], "startDateTime": None, "dueDateTime": "not a date"}
    fact = fact_from_card(TaskCard.model_validate(raw), tz=TZ)
    assert fact.start_at is None and fact.due_at is None


def test_list_row_lead_and_defaults():
    raw = data("tasks_list_p0_s100")["content"][0]
    only_lead_object = {**raw, "leadEmployeeId": None, "lead": {"id": "L1", "name": "Lead", "lead": True}, "assignees": []}
    assert fact_from_list_row(TaskListRow.model_validate(only_lead_object), tz=TZ).lead_id == "L1"
    nothing = {**raw, "leadEmployeeId": None, "lead": None, "assignees": []}
    assert fact_from_list_row(TaskListRow.model_validate(nothing), tz=TZ).lead_id is None
    no_site = {**raw, "site": None}
    fact = fact_from_list_row(TaskListRow.model_validate(no_site), tz=TZ)
    assert fact.site_id is None and fact.site_name is None


def test_events_skip_unparseable_timestamps():
    rows = [Activity.model_validate({"actionType": "COMMENT_ADDED", "timestamp": "2026-08-01 10:00:00", "payload": {"a": 1}}),
            Activity.model_validate({"actionType": "COMMENT_ADDED", "timestamp": "garbage"}),
            Activity.model_validate({"actionType": "STATUS_CHANGED", "timestamp": None}),
            Activity.model_validate({"actionType": "APPROVED", "timestamp": [2026, 8, 2, 9, 0, 0]})]
    events = events_from_activity(rows, tz=TZ)
    assert [(e.action_type, e.at, dict(e.payload)) for e in events] == [
        ("COMMENT_ADDED", utc(2026, 8, 1, 7), {"a": 1}), ("APPROVED", utc(2026, 8, 2, 6), {})]
    assert events_from_activity([], tz=TZ) == []


def test_enrich_fact_rules():
    start = utc(2026, 8, 1, 6)
    created, comment = utc(2026, 8, 2, 6), utc(2026, 8, 5, 6)
    events = [event("TASK_CREATED", created), event("COMMENT_ADDED", comment), event("CLIENT_PIN_SENT", utc(2026, 8, 9, 6))]
    fact = enrich_fact(base_fact(start_at=start), events, approved_at=None)
    assert (fact.created_at, fact.last_activity_at, fact.status_since) == (created, comment, created)  # fallback: created
    assert fact.activity_count == 1
    # no events: everything falls back to the start; nothing is invented
    empty = enrich_fact(base_fact(start_at=start), [], approved_at=None)
    assert (empty.created_at, empty.last_activity_at, empty.status_since, empty.activity_count) == (None, start, start, 0)
    assert empty.enriched is True
    no_start = enrich_fact(base_fact(start_at=None), [], approved_at=None)
    assert no_start.last_activity_at is None and no_start.status_since is None
    # completed_at only for COMPLETED tasks
    done_events = [event("STATUS_CHANGED", utc(2026, 8, 6, 6), to="COMPLETED")]
    completed = enrich_fact(base_fact(status="COMPLETED"), done_events, approved_at=utc(2026, 8, 7, 6))
    assert completed.completed_at == utc(2026, 8, 6, 6)
    assert enrich_fact(base_fact(status="COMPLETED"), [], approved_at=utc(2026, 8, 7, 6)).completed_at == utc(2026, 8, 7, 6)
    assert enrich_fact(base_fact(status="COMPLETED"), [], approved_at=None).completed_at is None  # "completion time unknown"
    assert enrich_fact(base_fact(status="IN_PROGRESS"), done_events, approved_at=utc(2026, 8, 7, 6)).completed_at is None
    # the input fact is untouched (frozen) and an earlier TASK_CREATED wins
    original = base_fact()
    enrich_fact(original, events, approved_at=None)
    assert original.enriched is False and original.created_at is None
    two = enrich_fact(base_fact(), [event("TASK_CREATED", comment), event("TASK_CREATED", created)], approved_at=None)
    assert two.created_at == created


def test_details_checklist_done_and_subtask_rules():
    raw = data("details_5")
    raw["execution"]["preStartChecklistState"] = {"a": {"itemId": "a", "checked": True}, "b": {"itemId": "b", "checked": False}}
    raw["execution"]["completionChecklistState"] = {"c": {"itemId": "c", "checked": True}}
    raw["subtasks"] = [
        {"id": "s1", "title": "one", "status": "IN_PROGRESS", "dueDateTime": "2026-08-09 01:14:51",
         "assignee": {"id": "p1", "name": None, "lead": False}, "draftFlag": False},
        {"id": "s2", "title": "draft", "status": "NOT_STARTED", "draftFlag": True},
        {"id": "s3", "title": "no due", "status": "DONE", "dueDateTime": None, "draftFlag": False},
    ]
    details = TaskDetails.model_validate(raw)
    fact = detail_from_details(details, tz=TZ)
    assert fact.task.checklist_done == 2 and fact.task.checklist_total == 2
    assert [s.id for s in fact.subtasks] == ["s1", "s3"]  # drafts skipped
    first, second = fact.subtasks
    assert first.due_at == utc(2026, 8, 8, 22, 14, 51) and first.assignee == PersonRef("p1", "", False)
    assert second.due_at is None and second.assignee is None
    assert (first.parent_id, first.parent_title, first.parent_priority) == (raw["id"], raw["title"], raw["priority"])
    assert (first.site_id, first.site_name) == (raw["site"]["id"], raw["site"]["name"])
    assert fact.task.has_subtask_in_progress is True
    assert [s.id for s in subtasks_from_details(details, tz=TZ)] == ["s1", "s3"]


def test_details_without_optional_parts():
    raw = {"id": "d1", "title": "bare", "status": "NOT_STARTED"}
    fact = detail_from_details(TaskDetails.model_validate(raw), tz=TZ)
    assert fact.task.checklist_total == 0 and fact.task.checklist_done == 0 and fact.subtasks == ()
    assert fact.events == () and fact.approved_at is None and fact.task.site_id is None and fact.task.lead_id is None
    assert fact.task.enriched is True and fact.task.completed_at is None
    assert detail_from_details(TaskDetails.model_validate({**raw, "description": "why"}), tz=TZ).description == "why"


def test_details_lead_and_assignees():
    raw = data("details_1")
    fact = detail_from_details(TaskDetails.model_validate(raw), tz=TZ)
    assert fact.task.lead_id == raw["leadEmployeeId"] and fact.task.site_name == "maadi"
    assert fact.task.assignment_type == raw["assignmentType"]
    assert [a.id for a in fact.task.assignees] == [a["id"] for a in raw["assignees"]]
    assert (fact.task.subtasks_done, fact.task.subtasks_total) == (raw["subtaskDoneCount"], raw["subtaskTotalCount"])


def test_with_site():
    fact = base_fact()
    tagged = with_site(fact, "s1", "Maadi")
    assert (tagged.site_id, tagged.site_name) == ("s1", "Maadi") and fact.site_id is None and tagged.id == fact.id
