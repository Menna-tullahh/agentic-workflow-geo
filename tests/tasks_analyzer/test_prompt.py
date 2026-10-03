from __future__ import annotations

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.models.request import UnderstandContext, ValidationIssue
from app.modules.tasks_analyzer.semantic.catalog import (
    DIMENSIONS,
    FIELDS,
    LIST_SORT_FIELDS,
    METRICS,
    TIME_ANCHORS,
    TIME_PRESETS,
)
from app.modules.tasks_analyzer.semantic.roles import scope_for
from app.modules.tasks_analyzer.semantic.statuses import PRIORITIES, STORED_STATUSES
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from app.modules.tasks_analyzer.understanding.prompt import (
    build_repair_prompt,
    build_system_prompt,
    build_user_prompt,
)
from app.modules.tasks_analyzer.understanding.rulebook import FOLLOW_UP_RULES, RULES, render_rules


def ctx(role: str = "EMPLOYER", timezone: str = "Africa/Cairo") -> UnderstandContext:
    return UnderstandContext(now=FIXTURE_NOW, timezone=timezone, locale="en-US",
                             role_scope=scope_for(role), week_start="sunday")


def test_prompt_contains_vocabulary():
    prompt = build_system_prompt()
    for name in (*FIELDS, *METRICS, *DIMENSIONS, *STORED_STATUSES, *PRIORITIES, *TIME_PRESETS, *TIME_ANCHORS,
                 *LIST_SORT_FIELDS):
        assert name in prompt, name
    for shot in load_fewshots("A"):
        assert shot.question in prompt, shot.id
    # no follow-up rules or examples in the Phase A prompt
    assert "U33" not in prompt and "U34" not in prompt
    assert "With a previous request" not in prompt
    assert "Previous request:" not in prompt
    assert "what about last week?" not in prompt  # FS22, a Phase B example


def test_user_prompt_context():
    prompt = build_user_prompt("how many tasks are overdue?", ctx("SITE_SUPERVISOR"))
    assert "2026-10-03 (Saturday)" in prompt
    assert "Africa/Cairo" in prompt
    assert "Sunday" in prompt
    assert "The user can see only tasks at their own sites." in prompt
    assert prompt.startswith("CONTEXT\n")


# ---- extras (not in the P03 test table) ----


def test_user_prompt_exact_layout():
    prompt = build_user_prompt("كم مهمة متأخرة؟", ctx("SITE_SUPERVISOR"))
    assert prompt == "\n".join([
        "CONTEXT",
        "today: 2026-10-03 (Saturday), local time 08:00, timezone Africa/Cairo",
        "week starts on: Sunday",
        "user role: SITE_SUPERVISOR. The user can see only tasks at their own sites.",
        "previous request: none",
        "MESSAGE",
        "<<<",
        "كم مهمة متأخرة؟",
        ">>>",
    ])


def test_user_prompt_is_local_and_english():
    # 22:30 UTC on Oct 3 is already Sunday 01:30 in Cairo (UTC+3)
    late = UnderstandContext(now=FIXTURE_NOW.replace(hour=22, minute=30), timezone="Africa/Cairo", locale="ar-EG",
                             role_scope=scope_for("EMPLOYER"), week_start="monday")
    prompt = build_user_prompt("x", late)
    assert "2026-10-04 (Sunday), local time 01:30" in prompt
    assert "week starts on: Monday" in prompt
    assert "The user can see all tasks of the employer." in prompt  # always English, even for an ar-EG locale
    assert "2026-10-03 (Saturday), local time 08:00" in build_user_prompt("x", ctx(timezone="not/a-zone"))  # falls back


def test_user_prompt_roles():
    assert "The user can see only tasks assigned to them." in build_user_prompt("x", ctx("USER"))
    assert "The user has no access to task analytics." in build_user_prompt("x", ctx("HR_ADMIN"))
    assert "user role: UNKNOWN" in build_user_prompt("x", ctx("product_manager"))


def test_system_prompt_sections_and_caching():
    prompt = build_system_prompt()
    assert prompt is build_system_prompt()  # cached per flag
    assert build_system_prompt(include_follow_ups=True) is build_system_prompt(include_follow_ups=True)
    order = [prompt.index(marker) for marker in ("You convert ONE GeoInTime", "VOCABULARY", "RULES\n", "OUTPUT RULES", "EXAMPLES")]
    assert order == sorted(order)
    assert "There is no previous request: `is_follow_up` is always false." in prompt
    assert "Topics: `status_progress`" in prompt
    for rule_id, rule_text in RULES:
        if rule_id not in FOLLOW_UP_RULES:
            assert f"{rule_id}: {rule_text}" in prompt
    assert "Q: How many tasks are overdue?\nJSON: " in prompt  # examples: question, then compact one-line JSON
    assert "\n" not in prompt.split("Q: How many tasks are overdue?\nJSON: ")[1].split("\n")[0]


def test_output_rules():
    prompt = build_system_prompt()
    for line in ("Output every key; use null / [] / false when not applicable.", "All filter values are strings.",
                 "`@me` = the requesting user.", "Copy names and titles exactly as typed", "At most 3 queries.",
                 "`confidence` is 0–1."):
        assert line in prompt, line
    assert 'use `"queries": []`' in prompt
    assert "Subject `subtask` only supports fields" in prompt
    # user decision (2026-10-03): the LLM decides about a glued preposition. It drops «ل» in «لأحمد»
    # but must keep real names that start with ل / ب / و.
    assert "drop a preposition glued to the front of a name" in prompt
    assert "وليد" in prompt and "بسمة" in prompt and "لمياء" in prompt


def test_follow_up_prompt_is_the_phase_b_version():
    prompt = build_system_prompt(include_follow_ups=True)
    assert "U33:" in prompt and "U34:" in prompt
    assert "Previous request: " in prompt and "what about last week?" in prompt
    assert "There is no previous request" not in prompt


def test_rulebook():
    assert [rule_id for rule_id, _ in RULES] == [f"U{n:02d}" for n in range(1, 36)]
    assert "U33" not in render_rules(False) and "U34" not in render_rules(False)
    assert "U33" in render_rules(True) and render_rules(True).count("\n") == 34
    u35 = dict(RULES)["U35"]  # user decision: the LLM drops a glued preposition but keeps real names
    assert "«لأحمد» → «أحمد»" in u35 and "never cut a letter that belongs to the name" in u35


def test_repair_prompt():
    issues = [
        ValidationIssue(code="op_not_allowed_for_field", path="queries[0].filters[0].op", message="op 'gt' is not allowed"),
        ValidationIssue(code="unknown_value", path="queries[0].filters[1].values[0]", message="'x' is not valid"),
    ]
    prompt = build_repair_prompt("how many?", ctx(), '{"queries":[]}', issues)
    assert prompt.startswith(build_user_prompt("how many?", ctx()))
    assert "YOUR PREVIOUS JSON\n{\"queries\":[]}\nPROBLEMS" in prompt
    assert "- [op_not_allowed_for_field] queries[0].filters[0].op: op 'gt' is not allowed" in prompt
    assert "- [unknown_value] queries[0].filters[1].values[0]: 'x' is not valid" in prompt
    assert prompt.endswith("Return the full corrected JSON. Change only what the problems require.")
