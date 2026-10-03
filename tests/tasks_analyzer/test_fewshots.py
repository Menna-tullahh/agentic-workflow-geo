from __future__ import annotations

import re
from pathlib import Path

import yaml

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.models.request import UnderstandContext
from app.modules.tasks_analyzer.semantic.roles import scope_for
from app.modules.tasks_analyzer.understanding.canonicalizer import canonicalize
from app.modules.tasks_analyzer.understanding.fewshots import expand_compact, load_fewshots
from app.modules.tasks_analyzer.understanding.rulebook import RULES
from app.modules.tasks_analyzer.understanding.validator import coerce_and_validate

GOLDEN = Path(__file__).parent / "golden" / "questions.yaml"
CTX = UnderstandContext(now=FIXTURE_NOW, timezone="Africa/Cairo", locale="en-US",
                        role_scope=scope_for("EMPLOYER"), week_start="sunday")


def test_fewshots_expand_and_validate():
    shots = load_fewshots("B")  # every example, Phase A and B
    assert len(shots) == 24
    for shot in shots:
        coerced, issues, notes = coerce_and_validate(shot.output, CTX)
        assert issues == [], (shot.id, issues)
        assert notes == [], (shot.id, notes)  # the examples must already be in canonical form
        if coerced.queries:  # clarification / out-of-scope examples have no queries to canonicalize
            canonical = canonicalize(coerced, CTX, language=shot.lang, source_text=shot.question)
            assert canonical.queries, shot.id


def test_fewshots_cover_rules():
    covered: set[str] = set()
    for shot in load_fewshots("A"):
        covered |= set(shot.rules)
    for item in yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))["items"]:
        covered |= set(item.get("rules", []))
    required = {rule_id for rule_id, _ in RULES if rule_id not in ("U33", "U34")}
    assert required == {f"U{n:02d}" for n in range(1, 33)} | {"U35"}
    assert required - covered == set(), sorted(required - covered)


# ---- extras (not in the P03 test table) ----


def test_phase_split_and_previous_links():
    phase_a, everything = load_fewshots("A"), load_fewshots("B")
    assert [s.id for s in phase_a] == [f"FS{n:02d}" for n in range(1, 21)]
    assert [s.id for s in everything][-4:] == ["FS21", "FS22", "FS23", "FS24"]
    by_id = {s.id: s for s in everything}
    assert by_id["FS21"].previous == by_id["FS10"].output
    assert by_id["FS24"].previous == by_id["FS03"].output
    assert all(s.previous is None for s in phase_a)
    assert all(s.output.is_follow_up for s in everything[-4:])
    assert load_fewshots("A") == load_fewshots("A")  # cached, stable


def test_expand_compact_fills_defaults():
    req = expand_compact({"queries": [{"topic": "status_progress", "shape": "summary"}]})
    assert req.is_follow_up is False and req.needs_clarification is False and req.out_of_scope is False
    assert req.clarification_question is None and req.out_of_scope_reason is None and req.confidence == 0.9
    query = req.queries[0]
    assert query.subject == "task" and query.metrics == [] and query.filters == [] and query.time_window is None
    assert query.group_by == [] and query.sort is None and query.limit is None and query.target_task is None
    assert query.stale_after_days is None and query.yes_no is False

    full = expand_compact({"queries": [{
        "topic": "overdue_stale", "shape": "list",
        "filters": [["priority", "in", ["URGENT"]], ["is_overdue", "is_true", []]],
        "time_window": {"on": "due_date", "preset": "next_n_days", "n_days": 2},
        "sort": {"by": "due_at", "direction": "asc"},
    }]})
    q = full.queries[0]
    assert [(f.field, f.op, f.values) for f in q.filters] == [("priority", "in", ["URGENT"]), ("is_overdue", "is_true", [])]
    assert (q.time_window.n_days, q.time_window.from_date, q.time_window.to_date) == (2, None, None)
    assert expand_compact({"out_of_scope": True, "out_of_scope_reason": "write_action"}).queries == []


def test_every_phase_a_name_is_copied_as_typed():
    # Names in the examples come from the question (same script, no translation). A glued preposition
    # may be dropped («لأحمد» → «أحمد»), so the name only has to appear inside the question text.
    for shot in load_fewshots("B"):
        for query in shot.output.queries:
            names = [v for f in query.filters if f.field in ("site", "assignee", "lead") for v in f.values
                     if v != "@me"]
            if query.target_task:
                names.append(query.target_task)
            for name in names:
                assert re.search(re.escape(name), shot.question, re.IGNORECASE), (shot.id, name)
