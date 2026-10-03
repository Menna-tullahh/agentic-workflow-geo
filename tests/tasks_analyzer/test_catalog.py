from __future__ import annotations

import pytest

from app.modules.tasks_analyzer.semantic import catalog
from app.modules.tasks_analyzer.semantic.catalog import (
    ASSIGNMENT_TYPE_VALUES,
    CATEGORY_LABELS,
    DIMENSIONS,
    FIELDS,
    METRICS,
    OPS_BY_TYPE,
    PRIORITY_VALUES,
    STATUS_VALUES,
    SUBTASK_STATUS_VALUES,
    TIME_ANCHORS,
    TIME_PRESETS,
    label,
    lookup_enum_synonym,
)
from app.modules.tasks_analyzer.semantic.statuses import (
    ASSIGNMENT_TYPES,
    CATEGORY_VALUES,
    PRIORITIES,
    STORED_STATUSES,
    SUBTASK_STATUSES,
)


def test_catalog_ops_and_values():
    for spec in FIELDS.values():
        assert spec.ops == OPS_BY_TYPE[spec.type]
        if spec.type == "enum":
            assert spec.values, spec.name
        else:
            assert spec.values == (), spec.name
    assert {name for name, spec in FIELDS.items() if spec.allows_me} == {"assignee", "lead"}
    # Rule 2: enum values equal the tuples in statuses.py
    assert FIELDS["status"].values == STORED_STATUSES
    assert FIELDS["status_category"].values == CATEGORY_VALUES
    assert FIELDS["priority"].values == PRIORITIES
    assert FIELDS["assignment_type"].values == ASSIGNMENT_TYPES
    assert FIELDS["subtask_status"].values == SUBTASK_STATUSES


def test_catalog_has_arabic_synonyms():
    tables = {
        "status": STATUS_VALUES, "category": CATEGORY_LABELS, "priority": PRIORITY_VALUES,
        "subtask_status": SUBTASK_STATUS_VALUES, "assignment_type": ASSIGNMENT_TYPE_VALUES,
        "preset": TIME_PRESETS, "anchor": TIME_ANCHORS,
    }
    for kind, table in tables.items():
        assert table, kind
        for key, spec in table.items():
            assert spec.value == key
            assert spec.label_ar.strip(), (kind, key)
            assert spec.label_en.strip(), (kind, key)
    assert set(STATUS_VALUES) == set(STORED_STATUSES)
    assert set(PRIORITY_VALUES) == set(PRIORITIES)
    assert set(CATEGORY_LABELS) == set(CATEGORY_VALUES)
    for spec in (*FIELDS.values(), *METRICS.values(), *DIMENSIONS.values()):
        assert spec.synonyms_ar, spec.name  # every field, metric and dimension has Arabic cues


def test_lookup_enum_synonym():
    assert lookup_enum_synonym("status", "in progress") == "IN_PROGRESS"
    assert lookup_enum_synonym("status", "معلقة") == "ON_HOLD"
    assert lookup_enum_synonym("priority", "urgent") == "URGENT"
    assert lookup_enum_synonym("status", "x") is None


# ---- extras (not in the P02 test table) ----


def test_lookup_enum_synonym_is_case_and_space_insensitive():
    for text in ("IN_PROGRESS", "In Progress", "  in   progress ", "in-progress", "ongoing"):
        assert lookup_enum_synonym("status", text) == "IN_PROGRESS"
    assert lookup_enum_synonym("category", "Waiting for client") == "waiting_client"
    assert lookup_enum_synonym("category", "open") == "open"
    assert lookup_enum_synonym("subtask_status", "done") == "DONE"
    assert lookup_enum_synonym("assignment_type", "فريق") == "TEAM"
    assert lookup_enum_synonym("priority", "ASAP") == "URGENT"
    assert lookup_enum_synonym("no_such_kind", "urgent") is None
    assert lookup_enum_synonym("status", "") is None


def test_label():
    assert label("status", "ON_HOLD", "en") == "On hold"
    assert label("status", "ON_HOLD", "ar") == "معلقة"
    assert label("status", "ON_HOLD", "ar-EG") == "معلقة"
    assert label("priority", "HIGH", "en-US") == "High"
    assert label("category", "in_review", "en") == "In review"
    assert label("status", "SOMETHING_NEW", "en") == "SOMETHING_NEW"  # unknown → unchanged


def test_catalog_names_match_the_spec_lists():
    # These are the same lists P03 writes out as Literal types.
    assert list(FIELDS) == ["status", "status_category", "priority", "site", "assignee", "lead", "title",
                            "assignment_type", "is_overdue", "is_due_soon", "is_late_start", "is_stale", "is_draft",
                            "has_subtasks", "completed_late", "days_overdue", "due_in_days", "idle_days",
                            "days_in_status", "progress_pct", "subtask_status"]
    assert list(METRICS) == ["task_count", "share_pct", "open_count", "completion_rate", "overdue_count",
                             "overdue_rate", "avg_days_overdue", "max_days_overdue", "avg_progress_pct",
                             "subtask_completion_rate", "due_soon_count", "late_start_count", "stale_count",
                             "avg_idle_days", "max_idle_days", "avg_days_in_status", "completed_count",
                             "completed_late_count", "on_time_rate"]
    assert list(DIMENSIONS) == ["status", "status_category", "priority", "site", "assignee", "assignment_type",
                                "overdue_bucket", "due_date", "subtask_status", "parent_task"]
    assert list(TIME_PRESETS) == ["today", "yesterday", "tomorrow", "this_week", "last_week", "next_week",
                                  "this_month", "last_month", "next_month", "last_n_days", "next_n_days",
                                  "before_today", "custom"]
    assert list(TIME_ANCHORS) == ["scheduled", "due_date", "start_date", "completed_date", "last_activity"]
    assert set(catalog.TIME_PRESET_MEANINGS) == set(TIME_PRESETS)
    assert set(catalog.TIME_ANCHOR_MEANINGS) == set(TIME_ANCHORS)


def test_metric_flags_and_dimensions():
    needs = {name for name, spec in METRICS.items() if spec.needs_activity}
    assert needs == {"stale_count", "avg_idle_days", "max_idle_days", "avg_days_in_status",
                     "completed_late_count", "on_time_rate"}
    assert all(spec.unit in ("count", "pct", "days") for spec in METRICS.values())
    enriched = {name for name, spec in FIELDS.items() if spec.source == "enriched"}
    assert enriched == {"is_stale", "completed_late", "idle_days", "days_in_status"}
    subtask_dims = {name for name, spec in DIMENSIONS.items() if spec.subject == "subtask"}
    assert subtask_dims == {"subtask_status", "parent_task"}


@pytest.mark.parametrize("kind", ["status", "category", "priority", "subtask_status", "assignment_type"])
def test_every_value_resolves_to_itself(kind):
    for code, spec in catalog._VALUES_BY_KIND[kind].items():
        assert lookup_enum_synonym(kind, code) == code
        assert lookup_enum_synonym(kind, spec.label_en) == code
        assert lookup_enum_synonym(kind, spec.label_ar) == code
