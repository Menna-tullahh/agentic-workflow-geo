from __future__ import annotations

from typing import get_args

from app.modules.tasks_analyzer.models import request as m
from app.modules.tasks_analyzer.semantic.catalog import (
    DIMENSIONS,
    FIELDS,
    METRICS,
    OPS_BY_TYPE,
    TIME_ANCHORS,
    TIME_PRESETS,
)
from app.modules.tasks_analyzer.semantic.statuses import STORED_STATUSES
from app.modules.tasks_analyzer.topics import TOPIC_PACKS

LLM_MODELS = (m.Filter, m.TimeWindow, m.Sort, m.AnalyticsQuery, m.AnalyticsRequest)


def test_literals_match_catalog():
    assert get_args(m.FieldName) == tuple(FIELDS)
    assert get_args(m.MetricName) == tuple(METRICS)
    assert get_args(m.DimensionName) == tuple(DIMENSIONS)
    assert get_args(m.StatusValue) == STORED_STATUSES


def test_schema_has_no_defaults():
    for model in LLM_MODELS:
        assert model.model_config.get("extra") == "forbid", model.__name__
        for name, info in model.model_fields.items():
            assert info.is_required(), f"{model.__name__}.{name} has a default"


# ---- extras (not in the P03 test table) ----


def test_other_literals_match_the_catalog():
    assert set(get_args(m.OpName)) == {op for ops in OPS_BY_TYPE.values() for op in ops}
    assert get_args(m.PresetName) == tuple(TIME_PRESETS)
    assert get_args(m.AnchorName) == tuple(TIME_ANCHORS)
    assert get_args(m.TopicName) == tuple(TOPIC_PACKS)


def _walk(schema: dict, defs: dict, seen: list[str]) -> None:
    if schema.get("type") == "object" or "properties" in schema:
        assert schema.get("additionalProperties") is False, schema.get("title")
        assert sorted(schema.get("required", [])) == sorted(schema["properties"]), schema.get("title")
        seen.append(schema.get("title", "?"))
        for sub in schema["properties"].values():
            _walk(sub, defs, seen)
    for key in ("anyOf", "oneOf", "allOf"):
        for sub in schema.get(key, []):
            _walk(sub, defs, seen)
    if "items" in schema:
        _walk(schema["items"], defs, seen)


def test_json_schema_is_openai_strict_compatible():
    # Strict structured outputs need: every object closed, every property required.
    schema = m.AnalyticsRequest.model_json_schema()
    defs = schema.get("$defs", {})
    seen: list[str] = []
    _walk(schema, defs, seen)
    for definition in defs.values():
        _walk(definition, defs, seen)
    assert {"AnalyticsRequest", "AnalyticsQuery", "Filter", "TimeWindow", "Sort"} <= set(seen)


def test_internal_models_may_have_defaults():
    assert m.ValidationIssue(code="x", path="p", message="m").repairable is True
    assert m.ValidationIssue(code="x", path="p", message="m", repairable=False).repairable is False
