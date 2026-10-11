from __future__ import annotations

import pytest

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.models.request import (
    AnalyticsQuery,
    AnalyticsRequest,
    Filter,
    UnderstandContext,
)
from app.modules.tasks_analyzer.semantic.roles import scope_for
from app.modules.tasks_analyzer.understanding.extractor import understand
from app.modules.tasks_analyzer.understanding.fewshots import load_fewshots
from tests.helpers.fake_llm import FakeLLM


def ctx(role: str = "EMPLOYER", locale: str = "en-US") -> UnderstandContext:
    return UnderstandContext(now=FIXTURE_NOW, timezone="Africa/Cairo", locale=locale,
                             role_scope=scope_for(role), week_start="sunday")


def shot(shot_id: str) -> AnalyticsRequest:
    return next(s.output for s in load_fewshots("B") if s.id == shot_id)


def query(**overrides) -> AnalyticsQuery:
    base = dict(topic="overdue_stale", shape="list", subject="task", metrics=[], filters=[], time_window=None,
                group_by=[], sort=None, limit=None, target_task=None, stale_after_days=None, yes_no=False)
    base.update(overrides)
    return AnalyticsQuery(**base)


def request(*queries: AnalyticsQuery, **overrides) -> AnalyticsRequest:
    base = dict(queries=list(queries), is_follow_up=False, needs_clarification=False, clarification_question=None,
                out_of_scope=False, out_of_scope_reason=None, confidence=0.9)
    base.update(overrides)
    return AnalyticsRequest(**base)


BAD_OP = request(query(filters=[Filter(field="priority", op="gt", values=["HIGH"])]))   # op_not_allowed_for_field
BAD_VALUE = request(query(filters=[Filter(field="status", op="in", values=["BOGUS"])]))  # unknown_value
GOOD = shot("FS11")
QUESTION = "Which urgent tasks are more than 3 days late?"


def test_understand_happy_path():
    llm = FakeLLM([shot("FS11")])
    result = understand(QUESTION, ctx(), llm)
    outcome = result.outcome
    assert outcome.kind == "analytics" and outcome.language == "en" and outcome.llm_calls == 1
    assert len(llm.calls) == 1 and llm.calls[0]["output_model"] is AnalyticsRequest
    assert len(outcome.request.queries) == 1
    q = outcome.request.queries[0]
    assert "implied_overdue" in q.defaults_applied and "drafts_excluded" in q.defaults_applied
    assert outcome.request.source_text == QUESTION and outcome.request.is_follow_up is False
    assert outcome.message_key is None and outcome.out_of_scope_reason is None and outcome.issues == []


def test_understand_repair():
    llm = FakeLLM([BAD_OP, GOOD])
    outcome = understand(QUESTION, ctx(), llm).outcome
    assert outcome.kind == "analytics" and outcome.llm_calls == 2 and len(llm.calls) == 2
    repair_prompt = llm.calls[1]["user_prompt"]
    assert "op_not_allowed_for_field" in repair_prompt and "YOUR PREVIOUS JSON" in repair_prompt
    assert llm.calls[0]["user_prompt"] != repair_prompt
    assert llm.calls[0]["system_prompt"] == llm.calls[1]["system_prompt"]


def test_understand_repair_fails():
    llm = FakeLLM([BAD_OP, BAD_VALUE])
    outcome = understand(QUESTION, ctx(), llm).outcome
    assert outcome.kind == "clarification" and outcome.message_key == "ta.clarify.generic"
    assert outcome.llm_calls == 2 and len(llm.calls) == 2
    assert outcome.issues and outcome.issues[0].code == "unknown_value"  # the last validation issues


def test_understand_parse_failure():
    llm = FakeLLM([None, None])
    outcome = understand(QUESTION, ctx(), llm).outcome
    assert outcome.kind == "clarification" and outcome.message_key == "ta.clarify.generic"
    assert outcome.llm_calls == 2 and len(llm.calls) == 2
    assert llm.calls[0]["user_prompt"] == llm.calls[1]["user_prompt"]  # the retry is identical


def test_understand_unconfigured():
    llm = FakeLLM([], configured=False)
    result = understand(QUESTION, ctx(), llm)
    assert result.outcome.kind == "unavailable" and result.outcome.message_key == "ta.error.llm_unavailable"
    assert result.outcome.llm_calls == 0 and llm.calls == []
    assert result.outcome.request is None


def test_understand_out_of_scope():
    outcome = understand("Mark the HVAC calibration task as done", ctx(), FakeLLM([shot("FS19")])).outcome
    assert outcome.kind == "out_of_scope" and outcome.message_key == "ta.oos.write_action"
    assert outcome.out_of_scope_reason == "write_action" and outcome.request is None and outcome.llm_calls == 1


def test_understand_clarification():
    fs18 = shot("FS18")
    outcome = understand("How far along is it?", ctx(), FakeLLM([fs18])).outcome
    assert outcome.kind == "clarification"
    assert outcome.message_text == fs18.clarification_question == "Which task do you mean? Please tell me its name."
    assert outcome.message_key is None and outcome.request is None


def test_detail_without_target():
    llm = FakeLLM([request(query(topic="status_progress", shape="detail"))])
    outcome = understand("How far along is the thing?", ctx(), llm).outcome
    assert outcome.kind == "clarification" and outcome.message_key == "ta.clarify.which_task_missing"
    assert len(llm.calls) == 1 and outcome.llm_calls == 1  # not repairable, so no repair call
    assert [i.code for i in outcome.issues] == ["detail_needs_target"]


# ---- extras (not in the P03 test table) ----


def test_every_out_of_scope_reason_has_a_message():
    for reason in ("not_tasks", "write_action", "trend_history", "other"):
        req = request(out_of_scope=True, out_of_scope_reason=reason)
        outcome = understand("x", ctx(), FakeLLM([req])).outcome
        assert (outcome.kind, outcome.message_key, outcome.out_of_scope_reason) == ("out_of_scope", f"ta.oos.{reason}", reason)
    unknown = understand("x", ctx(), FakeLLM([request(out_of_scope=True)])).outcome
    assert unknown.message_key == "ta.oos.other" and unknown.out_of_scope_reason == "other"


def test_clarification_without_a_question_falls_back_to_generic():
    for question in (None, "", "   "):
        outcome = understand("x", ctx(), FakeLLM([request(needs_clarification=True, clarification_question=question)])).outcome
        assert outcome.kind == "clarification" and outcome.message_key == "ta.clarify.generic"
        assert outcome.message_text is None


def test_out_of_scope_wins_over_clarification():
    req = request(out_of_scope=True, out_of_scope_reason="not_tasks", needs_clarification=True,
                  clarification_question="Which?")
    assert understand("x", ctx(), FakeLLM([req])).outcome.kind == "out_of_scope"


def test_never_more_than_three_calls():
    # parse failure, then a bad answer, then the repair works: exactly 3 calls
    llm = FakeLLM([None, BAD_OP, GOOD])
    outcome = understand(QUESTION, ctx(), llm).outcome
    assert outcome.kind == "analytics" and outcome.llm_calls == 3 and len(llm.calls) == 3
    # ... and when the repair is bad too, it still stops at 3 (FakeLLM raises if asked a 4th time)
    llm = FakeLLM([None, BAD_OP, BAD_VALUE])
    outcome = understand(QUESTION, ctx(), llm).outcome
    assert outcome.kind == "clarification" and outcome.llm_calls == 3
    # a repair call that fails to parse ends in a clarification as well
    llm = FakeLLM([BAD_OP, None])
    outcome = understand(QUESTION, ctx(), llm).outcome
    assert outcome.kind == "clarification" and outcome.message_key == "ta.clarify.generic" and outcome.llm_calls == 2


def test_second_attempt_can_succeed_after_a_parse_failure():
    llm = FakeLLM([None, GOOD])
    outcome = understand(QUESTION, ctx(), llm).outcome
    assert outcome.kind == "analytics" and outcome.llm_calls == 2


def test_an_llm_wrapper_that_raises_counts_as_a_failed_parse():
    def boom(system_prompt, user_prompt, output_model):
        raise RuntimeError("network down")

    result = understand(QUESTION, ctx(), FakeLLM([boom, GOOD]))
    assert result.outcome.kind == "analytics" and result.outcome.llm_calls == 2
    errors = [payload["error"] for kind, payload, _ in result.events if kind == "understand.llm_output"]
    assert errors == ["RuntimeError", None]


def test_events():
    result = understand(QUESTION, ctx(), FakeLLM([BAD_OP, GOOD]))
    kinds = [kind for kind, _, _ in result.events]
    assert kinds == ["understand.input", "understand.llm_output", "understand.validation",
                     "understand.llm_output", "understand.validation", "understand.outcome"]
    by_kind = {kind: payload for kind, payload, _ in result.events}
    assert by_kind["understand.input"] == {"chars": len(QUESTION), "language": "en"}
    first = next(p for k, p, _ in result.events if k == "understand.llm_output")
    assert first["attempt"] == 1 and first["parse_ok"] is True and len(first["sha256"]) == 64
    assert len(first["preview"]) <= 400
    validations = [p for k, p, _ in result.events if k == "understand.validation"]
    assert [v["attempt"] for v in validations] == [1, 2]
    assert validations[0]["issues"][0]["code"] == "op_not_allowed_for_field" and validations[1]["issues"] == []
    assert by_kind["understand.outcome"]["kind"] == "analytics" and by_kind["understand.outcome"]["queries"] == 1
    assert "drafts_excluded" in by_kind["understand.outcome"]["defaults_applied"]
    assert all(severity in ("debug", "info", "warning", "error") for _, _, severity in result.events)


def test_events_for_non_analytics_outcomes():
    unavailable = understand(QUESTION, ctx(), FakeLLM([], configured=False))
    assert [k for k, _, _ in unavailable.events] == ["understand.input", "understand.outcome"]
    assert unavailable.events[-1][1]["kind"] == "unavailable" and unavailable.events[-1][2] == "warning"
    parse_failure = understand(QUESTION, ctx(), FakeLLM([None, None]))
    parse_outputs = [p for k, p, _ in parse_failure.events if k == "understand.llm_output"]
    assert [p["parse_ok"] for p in parse_outputs] == [False, False] and parse_outputs[0]["error"] == "parse_failed"
    assert parse_failure.events[-1][1] == {"kind": "clarification", "queries": 0, "defaults_applied": []}


def test_the_message_is_cleaned_before_the_llm_sees_it():
    llm = FakeLLM([shot("FS07")])
    outcome = understand("  كم   مهمة ـمتأخرة ٣  ", ctx(locale="ar-EG"), llm).outcome
    assert outcome.language == "ar"
    assert "كم مهمة متأخرة 3" in llm.calls[0]["user_prompt"]
    assert outcome.request.source_text == "كم مهمة متأخرة 3" and outcome.request.language == "ar"


def test_role_scope_reaches_the_prompt_and_the_canonicalizer():
    mine = request(query(filters=[Filter(field="assignee", op="in", values=["me"])]))
    employer = understand(QUESTION, ctx("EMPLOYER"), FakeLLM([mine])).outcome
    assert "me_is_all" in employer.request.queries[0].defaults_applied
    llm = FakeLLM([mine])
    supervisor = understand(QUESTION, ctx("SITE_SUPERVISOR"), llm).outcome
    assert "me_is_all" not in supervisor.request.queries[0].defaults_applied
    assert any(f.field == "assignee" and f.values == ["@me"] for f in supervisor.request.queries[0].filters)
    assert "SITE_SUPERVISOR" in llm.calls[0]["user_prompt"]


def test_summary_question_expands():
    outcome = understand("How are my tasks?", ctx(), FakeLLM([shot("FS09")])).outcome
    assert outcome.kind == "analytics" and outcome.request.summary_topic == "status_progress"
    assert [q.section for q in outcome.request.queries] == ["status", "headline", "today", "in_review"]


@pytest.mark.parametrize("fewshot_id", [f"FS{n:02d}" for n in range(1, 18)])
def test_every_analytics_fewshot_goes_through_understand(fewshot_id):
    outcome = understand("q", ctx(), FakeLLM([shot(fewshot_id)])).outcome
    assert outcome.kind == "analytics" and outcome.llm_calls == 1 and outcome.issues == []


# ------------------------------------------------------------------ debug tracing (attempts, system prompt)


def test_every_llm_call_is_recorded_with_its_purpose_prompt_and_parsed_request():
    from app.modules.tasks_analyzer.understanding.prompt import build_system_prompt
    llm = FakeLLM([BAD_OP, GOOD])
    result = understand(QUESTION, ctx(), llm)
    first, second = result.attempts
    assert (first["attempt"], first["purpose"]) == (1, "extract") and (second["attempt"], second["purpose"]) == (2, "repair")
    assert first["user_prompt"] == llm.calls[0]["user_prompt"] and second["user_prompt"] == llm.calls[1]["user_prompt"]
    assert first["llm_request"]["queries"][0]["filters"][0]["op"] == "gt"      # what the LLM returned, before the fix
    assert second["llm_request"]["queries"][0]["filters"][0]["op"] == "in"
    assert result.system_prompt == build_system_prompt() == llm.calls[0]["system_prompt"]


def test_a_parse_failure_is_recorded_as_an_attempt_without_a_request():
    llm = FakeLLM([None, None])
    result = understand(QUESTION, ctx(), llm)
    assert [(a["purpose"], a["llm_request"]) for a in result.attempts] == [("extract", None), ("retry", None)]
    assert result.attempts[0]["user_prompt"] == result.attempts[1]["user_prompt"]


def test_no_attempts_when_the_llm_is_not_configured():
    result = understand(QUESTION, ctx(), FakeLLM([], configured=False))
    assert result.attempts == [] and result.outcome.kind == "unavailable"
