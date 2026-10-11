"""The real failure, end to end: 'how many tasks in progress?' answered 'There are no tasks in progress.' while the
data said 34 (here 35, the fixture's number). The answer must now state the figure or fall back to the template."""
from __future__ import annotations

import json

from tests.helpers.e2e import ask

SAYS_NONE = {"response_text": "There are no tasks in progress.", "follow_ups": []}
SAYS_35 = {"response_text": "There are 35 tasks in progress.", "follow_ups": ["Which ones are overdue?"]}
DEBUG = {"TASKS_ANALYZER_DEBUG": True}


def test_the_model_only_sees_the_total_for_a_count_question():
    _, data, graph = ask("FS02", answer_outputs=[SAYS_35])
    sent = json.loads(graph.llm_answer.calls[0]["user_prompt"])["results"][0]
    assert set(sent) == {"shape", "interpretation", "totals"} and sent["totals"] == {"task_count": 35.0}
    assert data["answer"] == {"source": "llm", "grounding": "pass", "follow_ups": ["Which ones are overdue?"]}


def test_no_tasks_next_to_a_real_total_is_refused_and_rewritten():
    state, data, graph = ask("FS02", answer_outputs=[SAYS_NONE, SAYS_35], settings_overrides=DEBUG)
    assert state["response_text"] == "There are 35 tasks in progress."
    assert data["answer"]["grounding"] == "retry_pass" and len(graph.llm_answer.calls) == 2
    assert "the data is not empty (task_count = 35)" in graph.llm_answer.calls[1]["user_prompt"]
    first, second = data["debug"]["answer"]["attempts"]
    assert (first["issues"], first["accepted"], second["accepted"]) == (["missing_figures"], False, True)
    assert any(w.startswith("the first answer was refused and rewritten") and "missing_figures" in w
               for w in data["debug"]["overview"]["warnings"])


def test_a_model_that_keeps_saying_no_tasks_is_replaced_by_the_template():
    state, data, graph = ask("FS02", answer_outputs=[SAYS_NONE, SAYS_NONE], settings_overrides=DEBUG)
    assert state["response_text"].startswith("Tasks: 35")
    assert (data["answer"]["source"], data["answer"]["grounding"]) == ("template", "fallback")
    assert data["debug"]["answer"]["issues"] == ["missing_figures"]
    assert any("fell back to the template" in w and "missing_figures" in w for w in data["debug"]["overview"]["warnings"])
    done = [e for e in state["audit_log"] if e.event_type == "answer.done"][-1]
    assert done.payload["issues"] == ["missing_figures"] and done.severity == "warning"


def test_a_wrong_no_to_a_yes_no_question_is_refused():
    # FS08 «هل عندي مهام معلقة؟»: the capture has 6 tasks on hold, so the answer must be yes
    wrong = {"response_text": "لا، لا توجد مهام معلقة.", "follow_ups": []}
    right = {"response_text": "نعم، توجد 6 مهام معلقة.", "follow_ups": []}
    state, data, _ = ask("FS08", answer_outputs=[wrong, right], settings_overrides=DEBUG)
    assert state["response_text"] == "نعم، توجد 6 مهام معلقة."
    assert data["debug"]["answer"]["attempts"][0]["issues"] == ["missing_figures", "yes_no_mismatch"]
