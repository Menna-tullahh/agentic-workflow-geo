"""Builds the prompts of the understanding step. The vocabulary is rendered from the P02 catalog, never typed here."""
from __future__ import annotations

import json
from functools import lru_cache
from zoneinfo import ZoneInfo

from app.modules.tasks_analyzer.models.request import (
    CanonicalRequest,
    UnderstandContext,
    ValidationIssue,
)
from app.modules.tasks_analyzer.semantic import catalog
from app.modules.tasks_analyzer.semantic.roles import scope_sentence
from app.modules.tasks_analyzer.semantic.statuses import statuses_for_category
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from app.modules.tasks_analyzer.understanding.rulebook import render_rules
from app.modules.tasks_analyzer.understanding.validator import (
    SUBTASK_DIMENSIONS,
    SUBTASK_FIELDS,
    SUBTASK_METRICS,
)

DEFAULT_TIMEZONE = "Africa/Cairo"
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

ROLE_TEXT = (
    "You convert ONE GeoInTime task-analytics question into JSON that matches the AnalyticsRequest schema. "
    "You never answer the question and never invent data or IDs. "
    "Topics: `status_progress` (status, progress, completion, breakdowns) and `overdue_stale` "
    "(overdue, late, due soon, late start, stale / no activity, stuck in a status, completed late). "
    "Anything else is out of scope."
)


def _join(items: tuple[str, ...]) -> str:
    return "; ".join(items) if items else "-"


def _values_hint(spec: catalog.FieldSpec) -> str:
    if spec.type == "enum":
        return ",".join(spec.values)
    if spec.type == "entity":
        return "name as typed" + (" or @me" if spec.allows_me else "")
    if spec.type == "text":
        return "words from the title"
    if spec.type == "number":
        return "a number"
    return "-"


def _vocabulary() -> str:
    lines: list[str] = []
    lines.append("FIELDS (name | type | ops | values | meaning | phrases EN | phrases AR)")
    for f in catalog.FIELDS.values():
        lines.append(" | ".join([f.name, f.type, ",".join(f.ops), _values_hint(f), f.description,
                                 _join(f.synonyms_en), _join(f.synonyms_ar)]))
    lines.append("")
    lines.append("METRICS (name | unit | meaning | phrases EN | phrases AR)")
    for m in catalog.METRICS.values():
        lines.append(" | ".join([m.name, m.unit, m.description, _join(m.synonyms_en), _join(m.synonyms_ar)]))
    lines.append("")
    lines.append("DIMENSIONS (name | meaning | phrases EN | phrases AR)")
    for d in catalog.DIMENSIONS.values():
        lines.append(" | ".join([d.name, d.description, _join(d.synonyms_en), _join(d.synonyms_ar)]))
    lines.append("")
    lines.append("STATUS VALUES (code | EN synonyms | AR synonyms)")
    for v in catalog.STATUS_VALUES.values():
        lines.append(" | ".join([v.value, _join(v.synonyms_en), _join(v.synonyms_ar)]))
    lines.append("")
    lines.append("STATUS CATEGORIES (code | statuses)")
    for code in catalog.CATEGORY_LABELS:
        members = ", ".join(sorted(statuses_for_category(code))) if code != "open" else "every status except COMPLETED"
        lines.append(f"{code} | {members}")
    lines.append("")
    lines.append("PRIORITIES (code | EN synonyms | AR synonyms)")
    for v in catalog.PRIORITY_VALUES.values():
        lines.append(" | ".join([v.value, _join(v.synonyms_en), _join(v.synonyms_ar)]))
    lines.append("")
    lines.append("TIME PRESETS (name | meaning | AR phrases)")
    for name, v in catalog.TIME_PRESETS.items():
        lines.append(" | ".join([name, catalog.TIME_PRESET_MEANINGS[name], _join(v.synonyms_ar)]))
    lines.append("")
    lines.append("TIME ANCHORS (name | meaning | EN cues | AR cues)")
    for name, v in catalog.TIME_ANCHORS.items():
        lines.append(" | ".join([name, catalog.TIME_ANCHOR_MEANINGS[name], _join(v.synonyms_en), _join(v.synonyms_ar)]))
    lines.append("")
    lines.append("LIST SORT FIELDS: " + ", ".join(catalog.LIST_SORT_FIELDS))
    return "\n".join(lines)


def _output_rules() -> str:
    return "\n".join([
        "- Output every key; use null / [] / false when not applicable.",
        "- All filter values are strings.",
        "- `@me` = the requesting user.",
        "- Copy names and titles exactly as typed, but drop a preposition glued to the front of a name "
        "(«لأحمد» → «أحمد»); never cut a letter that belongs to the name (وليد, بسمة, لمياء stay as typed).",
        "- At most 3 queries.",
        '- For out_of_scope or needs_clarification use `"queries": []`.',
        "- `confidence` is 0–1.",
        "- Subject `subtask` only supports fields {" + ", ".join(sorted(SUBTASK_FIELDS)) + "}, metrics {"
        + ", ".join(sorted(SUBTASK_METRICS)) + "} and dimensions {" + ", ".join(sorted(SUBTASK_DIMENSIONS))
        + "}; subject `task` never uses subtask_status or parent_task.",
    ])


def _compact_json(model) -> str:
    return model.model_dump_json()


@lru_cache(maxsize=2)
def build_system_prompt(*, include_follow_ups: bool = False) -> str:
    sections = [ROLE_TEXT, "VOCABULARY\n" + _vocabulary()]
    rules = render_rules(include_follow_ups)
    if not include_follow_ups:
        rules += "\nThere is no previous request: `is_follow_up` is always false."
    sections.append("RULES\n" + rules)
    sections.append("OUTPUT RULES\n" + _output_rules())
    examples = []
    for shot in load_fewshots("B" if include_follow_ups else "A"):
        block = []
        if shot.previous is not None:
            block.append("Previous request: " + _compact_json(shot.previous))
        block.append("Q: " + shot.question)
        block.append("JSON: " + _compact_json(shot.output))
        examples.append("\n".join(block))
    sections.append("EXAMPLES\n" + "\n\n".join(examples))
    return "\n\n".join(sections)


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:  # unknown or empty zone name: fall back to the default
        return ZoneInfo(DEFAULT_TIMEZONE)


def _previous_text(previous: CanonicalRequest | None) -> str:
    if previous is None:
        return "none"
    queries = [q.model_dump(exclude={"index", "defaults_applied", "section"}) for q in previous.queries]
    return json.dumps({"queries": queries}, ensure_ascii=False, separators=(",", ":"))


def build_user_prompt(text: str, ctx: UnderstandContext, *, previous: CanonicalRequest | None = None) -> str:
    local = ctx.now.astimezone(_zone(ctx.timezone))
    return "\n".join([
        "CONTEXT",
        f"today: {local:%Y-%m-%d} ({_WEEKDAYS[local.weekday()]}), local time {local:%H:%M}, timezone {ctx.timezone}",
        f"week starts on: {ctx.week_start.capitalize()}",
        f"user role: {ctx.role_scope.role}. {scope_sentence(ctx.role_scope, 'en')}",
        f"previous request: {_previous_text(previous)}",
        "MESSAGE",
        "<<<",
        text,
        ">>>",
    ])


def build_repair_prompt(text: str, ctx: UnderstandContext, bad_json: str, issues: list[ValidationIssue]) -> str:
    problems = "\n".join(f"- [{i.code}] {i.path}: {i.message}" for i in issues)
    return "\n".join([
        build_user_prompt(text, ctx),
        "YOUR PREVIOUS JSON",
        bad_json,
        "PROBLEMS",
        problems,
        "Return the full corrected JSON. Change only what the problems require.",
    ])
