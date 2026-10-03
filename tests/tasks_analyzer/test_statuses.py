from __future__ import annotations

from app.modules.tasks_analyzer.semantic.statuses import (
    ASSIGNMENT_TYPES,
    CATEGORIES,
    CATEGORY_OF,
    CATEGORY_VALUES,
    DONE_STATUSES,
    OPEN_STATUSES,
    OVERDUE_OVERLAY,
    PRIORITIES,
    PRIORITY_RANK,
    STORED_STATUSES,
    SUBTASK_STATUSES,
    is_open,
    statuses_for_category,
)
from tests.helpers.fixtures import load_fixture


def _enums() -> dict:
    return load_fixture("lookups_enums")["response"]["content"]["data"]


def test_every_enum_status_mapped():
    enums = _enums()
    for status in enums["taskStatus"]:
        if status != "OVER_DUE":
            assert status in CATEGORY_OF, status
    assert "OVER_DUE" in enums["taskStatus"]
    assert OVERDUE_OVERLAY == "OVER_DUE"
    assert enums["subtaskStatus"] == list(SUBTASK_STATUSES)
    assert enums["taskPriority"] == list(PRIORITIES)
    assert enums["assignmentType"] == list(ASSIGNMENT_TYPES)


def test_row_fixture_statuses_covered():
    seen: set[str] = set()
    for name in ("tasks_list_p0_s100", "tasks_list_p1_s100", "tasks_list_p2_s100"):
        rows = load_fixture(name)["response"]["content"]["data"]["content"]
        assert rows
        seen |= {row["status"] for row in rows}
    assert seen <= set(STORED_STATUSES), seen - set(STORED_STATUSES)


def test_open_excludes_only_completed():
    assert OPEN_STATUSES == set(STORED_STATUSES) - {"COMPLETED"}
    assert statuses_for_category("open") == OPEN_STATUSES
    assert DONE_STATUSES == {"COMPLETED"}
    assert is_open("IN_PROGRESS") and is_open("PENDING_APPROVAL")
    assert not is_open("COMPLETED")
    assert not is_open(OVERDUE_OVERLAY)  # an overlay, never a stored status


# ---- extras (not in the P02 test table) ----


def test_categories_partition_the_stored_statuses():
    assert set(CATEGORY_OF) == set(STORED_STATUSES)
    assert set(CATEGORY_OF.values()) == set(CATEGORIES)
    assert CATEGORY_VALUES == CATEGORIES + ("open",)
    union: set[str] = set()
    for category in CATEGORIES:
        members = statuses_for_category(category)
        assert members and union.isdisjoint(members)
        union |= members
    assert union == set(STORED_STATUSES)
    assert statuses_for_category("in_review") == {"DONE_PENDING", "PENDING_VERIFICATION", "PENDING_APPROVAL"}
    assert statuses_for_category("nonsense") == frozenset()


def test_priority_rank_orders_urgent_first():
    assert sorted(PRIORITIES, key=PRIORITY_RANK.__getitem__) == list(PRIORITIES)
    assert set(PRIORITY_RANK) == set(PRIORITIES)
