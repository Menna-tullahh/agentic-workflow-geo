"""Format and coverage of the golden set (no LLM), plus tests of the comparison logic that eval_understanding.py uses."""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.models.request import UnderstandContext, UnderstandOutcome
from app.modules.tasks_analyzer.semantic.roles import normalize_role, scope_for
from app.modules.tasks_analyzer.understanding.canonicalizer import canonicalize
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from app.modules.tasks_analyzer.understanding.rulebook import RULES

REPO = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).parent / "golden" / "questions.yaml"
BANK = REPO / "docs" / "tasks_analyzer" / "question_bank.md"
SECTION_C_FAMILIES = {"C-write_action", "C-not_tasks", "C-trend_history", "C-other", "C-clarify"}
KINDS = {"analytics", "clarification", "out_of_scope"}
REASONS = {"not_tasks", "write_action", "trend_history", "other"}


def _load_eval_module():
    spec = importlib.util.spec_from_file_location("eval_understanding", REPO / "scripts" / "eval_understanding.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["eval_understanding"] = module
    spec.loader.exec_module(module)
    return module


ev = _load_eval_module()


def _items() -> list[dict]:
    data = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))
    assert data["version"] == 1
    return data["items"]


def test_time_window_keys_are_strings():
    # An unquoted `on:` is read by YAML as the boolean True and would silently drop the anchor check.
    for item in _items():
        for query in item["expect"].get("queries", []):
            window = query.get("time_window")
            if window is not None:
                assert all(isinstance(key, str) for key in window), item["id"]
                assert {"on", "preset"} <= set(window), item["id"]
                assert set(window) <= {"on", "preset", "n_days"}, item["id"]


def test_eval_loader_repairs_an_unquoted_on_key(tmp_path):
    path = tmp_path / "g.yaml"
    path.write_text(
        "version: 1\n"
        "items:\n"
        "  - id: x\n"
        "    expect:\n"
        "      queries:\n"
        "        - time_window: {on: due_date, preset: today}\n",
        encoding="utf-8",
    )
    window = ev.load_golden(path)[0]["expect"]["queries"][0]["time_window"]
    assert window == {"on": "due_date", "preset": "today"}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def test_golden_file_format():
    items = _items()
    ids = [item["id"] for item in items]
    assert len(ids) == len(set(ids)), "ids must be unique"
    bank = BANK.read_text(encoding="utf-8")
    bank_families = set(re.findall(r"^\| ((?:SP|OS)-\d\d) \|", bank, flags=re.M))
    assert len(bank_families) == 45  # SP-01..SP-24 and OS-01..OS-21
    rule_ids = {rule_id for rule_id, _ in RULES}

    for item in items:
        assert {"id", "family", "lang", "rules", "question", "expect"} <= set(item), item["id"]
        assert item["family"] in bank_families | SECTION_C_FAMILIES, item["id"]
        assert item["lang"] in ("en", "ar") and item["question"].strip(), item["id"]
        assert normalize_role(item.get("role", "EMPLOYER")) != "UNKNOWN", item["id"]
        assert set(item["rules"]) <= rule_ids and not set(item["rules"]) & {"U33", "U34"}, item["id"]
        expect = item["expect"]
        assert expect["kind"] in KINDS, item["id"]
        if expect["kind"] == "out_of_scope":
            assert expect["out_of_scope_reason"] in REASONS, item["id"]
        if expect["kind"] == "analytics":
            assert expect["queries"], item["id"]
            for query in expect["queries"]:
                assert set(query) <= {"topic", "shape", "subject", "metrics", "filters", "time_window", "group_by",
                                      "sort", "limit", "target_task", "stale_after_days", "yes_no"}, item["id"]
                for field, op, _values in ev._expected_filters(query.get("filters", [])):
                    assert field and op, item["id"]
        else:
            assert "queries" not in expect, item["id"]

    # coverage minimums
    families = {item["family"] for item in items}
    assert bank_families <= families, sorted(bank_families - families)
    assert sum(1 for item in items if item["lang"] == "ar") >= 15
    assert sum(1 for item in items if item["expect"]["kind"] != "analytics") >= 6
    assert sum(1 for item in items if normalize_role(item.get("role", "EMPLOYER")) != "EMPLOYER") >= 2
    assert len(items) >= 60

    # no question copied from the few-shots
    shots = {_norm(shot.question) for shot in load_fewshots("B")}
    copied = [item["id"] for item in items if _norm(item["question"]) in shots]
    assert copied == []


# ---- extras (not in the P03 test table): the comparison rules of the eval script ----


def outcome_for(output, *, role: str = "EMPLOYER", language: str = "en") -> UnderstandOutcome:
    ctx = UnderstandContext(now=FIXTURE_NOW, timezone="Africa/Cairo", locale="en-US",
                            role_scope=scope_for(role), week_start="sunday")
    canonical = canonicalize(output, ctx, language=language, source_text="q")
    return UnderstandOutcome(kind="analytics", language=language, request=canonical, message_key=None,
                             message_text=None, out_of_scope_reason=None, issues=[], llm_calls=1)


def shot(shot_id: str):
    return next(s.output for s in load_fewshots("B") if s.id == shot_id)


def item(expect: dict, **extra) -> dict:
    return {"id": "t", "family": "SP-01", "lang": "en", "rules": [], "question": "q", "expect": expect, **extra}


def test_compare_passes_a_matching_item():
    outcome = outcome_for(shot("FS11"))
    expect = {"kind": "analytics", "queries": [{
        "topic": "overdue_stale", "shape": "list",
        "filters": [["priority", "in", ["urgent"]], ["days_overdue", "gt", ["3"]]],  # values compared casefolded
        "sort": {"by": "days_overdue", "direction": "desc"}, "metrics": ["task_count"],
    }]}
    assert ev.compare_item(item(expect), outcome) == []


def test_compare_flags_wrong_and_unexpected_things():
    outcome = outcome_for(shot("FS11"))
    wrong_topic = ev.compare_item(item({"kind": "analytics", "queries": [{"topic": "status_progress"}]}), outcome)
    assert any("topic" in f for f in wrong_topic)
    missing = ev.compare_item(item({"kind": "analytics", "queries": [{"filters": [["site", "in", ["Maadi"]]]}]}), outcome)
    assert any("missing site" in f for f in missing)
    unexpected = ev.compare_item(item({"kind": "analytics", "queries": [{"filters": [["priority", "in", ["URGENT"]]]}]}), outcome)
    assert any("unexpected_filter days_overdue" in f for f in unexpected)  # an extra llm filter is a failure
    assert ev.compare_item(item({"kind": "analytics", "queries": [{"filters": []}]}), outcome)  # [] = none expected
    no_filters_key = ev.compare_item(item({"kind": "analytics", "queries": [{"shape": "list"}]}), outcome)
    assert no_filters_key == []  # leaving `filters` out means "not compared"
    wrong_values = ev.compare_item(item({"kind": "analytics", "queries": [{"filters": [
        ["priority", "in", ["HIGH"]], ["days_overdue", "gt", ["3"]]]}]}), outcome)
    assert any("missing priority" in f for f in wrong_values)


def test_compare_ignores_filters_added_by_defaults():
    outcome = outcome_for(shot("FS10"))  # open_only and drafts_excluded are added (origin "default")
    expect = {"kind": "analytics", "queries": [{"topic": "overdue_stale", "shape": "metric", "metrics": ["overdue_count"], "filters": []}]}
    assert ev.compare_item(item(expect), outcome) == []


def test_compare_query_count_summary_and_target():
    outcome = outcome_for(shot("FS11"))
    two = ev.compare_item(item({"kind": "analytics", "queries": [{"shape": "list"}, {"shape": "list"}]}), outcome)
    assert two == ["queries: expected 2, got 1"]

    summary = outcome_for(shot("FS09"))
    ok = ev.compare_item(item({"kind": "analytics", "queries": [{"topic": "status_progress", "shape": "summary"}]}), summary)
    assert ok == []
    wrong_topic = ev.compare_item(item({"kind": "analytics", "queries": [{"topic": "overdue_stale", "shape": "summary"}]}), summary)
    assert wrong_topic and "summary.topic" in wrong_topic[0]
    not_a_summary = ev.compare_item(item({"kind": "analytics", "queries": [{"shape": "summary"}]}), outcome)
    assert not_a_summary  # a plain list is not a summary expansion

    detail = outcome_for(shot("FS04"))  # target_task "HVAC calibration"
    for target in ("HVAC calibration", "hvac", "the HVAC calibration task"):
        assert ev.compare_item(item({"kind": "analytics", "queries": [{"shape": "detail", "target_task": target}]}), detail) == []
    assert ev.compare_item(item({"kind": "analytics", "queries": [{"target_task": "Fire drill"}]}), detail)


def test_compare_time_window_sort_group_by_and_scalars():
    outcome = outcome_for(shot("FS12"))  # next 2 days, due_date, sorted by due_at asc
    good = {"kind": "analytics", "queries": [{"time_window": {"on": "due_date", "preset": "next_n_days", "n_days": 2},
                                             "sort": {"by": "due_at", "direction": "asc"}, "limit": 10, "yes_no": False}]}
    assert ev.compare_item(item(good), outcome) == []
    bad = {"kind": "analytics", "queries": [{"time_window": {"preset": "this_week"}, "sort": {"direction": "desc"},
                                            "limit": 5, "group_by": ["site"], "subject": "subtask"}]}
    failures = ev.compare_item(item(bad), outcome)
    assert len(failures) == 5, failures
    no_window = ev.compare_item(item({"kind": "analytics", "queries": [{"time_window": {"on": "due_date"}}]}), outcome_for(shot("FS10")))
    assert no_window == ["q0.time_window: expected {'on': 'due_date'}, got none"]


def test_compare_kinds_and_reasons():
    def outcome(kind: str, reason: str | None = None) -> UnderstandOutcome:
        return UnderstandOutcome(kind=kind, language="en", request=None, message_key=None, message_text=None,
                                 out_of_scope_reason=reason, issues=[], llm_calls=1)

    assert ev.compare_item(item({"kind": "out_of_scope", "out_of_scope_reason": "write_action"}),
                           outcome("out_of_scope", "write_action")) == []
    assert ev.compare_item(item({"kind": "out_of_scope", "out_of_scope_reason": "write_action"}),
                           outcome("out_of_scope", "not_tasks")) == ["out_of_scope_reason: expected write_action, got not_tasks"]
    assert ev.compare_item(item({"kind": "out_of_scope"}), outcome("out_of_scope", "other")) == []
    assert ev.compare_item(item({"kind": "clarification"}), outcome("clarification")) == []
    assert ev.compare_item(item({"kind": "clarification"}), outcome("analytics")) == ["kind: expected clarification, got analytics"]
    assert ev.compare_item(item({"kind": "analytics", "queries": []}), outcome("unavailable")) == ["kind: expected analytics, got unavailable"]


def _result(item_id: str, family: str, lang: str, ok: bool, rules=("U01",)) -> dict:
    return {"id": item_id, "family": family, "lang": lang, "rules": list(rules), "question": "q",
            "failures": [] if ok else ["kind: expected analytics, got clarification"]}


def test_report_thresholds_and_exit_code():
    good = [_result(f"a{n}", "SP-01", "en", True) for n in range(9)] + [_result("b", "SP-02", "ar", True)]
    text, code = ev.build_report(good)
    assert code == 0 and "OVERALL: 10/10 = 100.0%" in text and "RESULT: PASS" in text

    # overall 90 % but one family with 2 items at 50 %  → fails the family rule
    mixed = [_result(f"a{n}", "SP-01", "en", True) for n in range(18)] + [_result("x", "SP-02", "en", True), _result("y", "SP-02", "en", False)]
    text, code = ev.build_report(mixed)
    assert code == 1 and "OVERALL: 19/20 = 95.0%" in text and "RESULT: FAIL" in text
    assert "- y [SP-02, en] q" in text and "kind: expected analytics" in text

    # overall below 90 %
    low = [_result(f"a{n}", "SP-01", "en", n < 8) for n in range(10)]
    assert ev.build_report(low)[1] == 1

    # Arabic below 85 % with everything else fine
    arabic = [_result(f"e{n}", "SP-01", "en", True) for n in range(90)] + \
             [_result(f"r{n}", "SP-02", "ar", n < 7) for n in range(10)]
    assert ev.build_report(arabic)[1] == 1  # overall 97 %, Arabic 70 %

    text, _ = ev.build_report(good)
    assert "BY LANGUAGE" in text and "BY FAMILY" in text and "BY RULE" in text


def test_load_golden_returns_the_items():
    assert [i["id"] for i in ev.load_golden(GOLDEN)] == [i["id"] for i in _items()]


@pytest.mark.parametrize("raw,expected", [
    (["status", "in", ["A", "b"]], ("status", "in", {"a", "b"})),
    ({"field": "site", "op": "in", "values": ["Maadi"]}, ("site", "in", {"maadi"})),
    (["is_overdue", "is_true", []], ("is_overdue", "is_true", set())),
    (["is_overdue", "is_true"], ("is_overdue", "is_true", set())),
])
def test_expected_filter_forms(raw, expected):
    assert ev._expected_filters([raw]) == [expected]


def test_any_of_filter_accepts_either_alternative():
    expect = {"kind": "analytics", "queries": [{"filters": [
        {"any_of": [["status", "in", ["PENDING_APPROVAL"]], ["status_category", "in", ["in_review"]]]}]}]}
    by_category = outcome_for(shot("FS10"))  # an overdue question: neither alternative is present
    failures = ev.compare_item(item(expect), by_category)
    assert any("missing status in ['pending_approval'] OR status_category in ['in_review']" in f for f in failures)

    from app.modules.tasks_analyzer.models.request import AnalyticsQuery, AnalyticsRequest, Filter

    def request_with(field: str, values: list[str]) -> AnalyticsRequest:
        query = AnalyticsQuery(topic="status_progress", shape="metric", subject="task", metrics=["task_count"],
                               filters=[Filter(field=field, op="in", values=values)], time_window=None, group_by=[],
                               sort=None, limit=None, target_task=None, stale_after_days=None, yes_no=False)
        return AnalyticsRequest(queries=[query], is_follow_up=False, needs_clarification=False,
                                clarification_question=None, out_of_scope=False, out_of_scope_reason=None,
                                confidence=0.9)

    assert ev.compare_item(item(expect), outcome_for(request_with("status", ["PENDING_APPROVAL"]))) == []
    assert ev.compare_item(item(expect), outcome_for(request_with("status_category", ["in_review"]))) == []
    other = ev.compare_item(item(expect), outcome_for(request_with("priority", ["HIGH"])))
    assert any("unexpected_filter priority" in f for f in other)  # a filter outside the alternatives still fails


def test_failure_report_shows_what_the_model_returned():
    outcome = outcome_for(shot("FS11"))
    described = ev.describe_outcome(outcome)
    assert "overdue_stale/list/task" in described and "priority in ['URGENT']" in described
    assert "days_overdue gt ['3']" in described and "is_draft" not in described  # only the LLM's own filters
    refusal = UnderstandOutcome(kind="out_of_scope", language="en", request=None, message_key="ta.oos.other",
                                message_text=None, out_of_scope_reason="other", issues=[], llm_calls=1)
    assert ev.describe_outcome(refusal) == "out_of_scope reason=other key=ta.oos.other"
    result = _result("x", "SP-01", "en", False)
    result["actual"] = described
    text, _ = ev.build_report([result])
    assert f"    got: {described}" in text


def test_select_items_by_family():
    items = ev.load_golden(GOLDEN)
    assert ev.select_items(items, None) == items
    assert ev.select_items(items, "") == items
    one = ev.select_items(items, "SP-01")
    assert one and {i["family"] for i in one} == {"SP-01"}
    several = ev.select_items(items, "SP-01, C-clarify")
    assert {i["family"] for i in several} == {"SP-01", "C-clarify"}
    assert ev.select_items(items, "NOPE-99") == []
