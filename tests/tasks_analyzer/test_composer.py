from app.modules.tasks_analyzer.answering.composer import compose_answer
from app.modules.tasks_analyzer.answering.prompt import build_system_prompt
from app.modules.tasks_analyzer.answering.templates import render_results
from app.modules.tasks_analyzer.topics import overdue_stale, status_progress
from tests.helpers.fake_llm import FakeLLM
from tests.helpers.results import metric, result, row

RESULTS = [result("metric", totals=[metric("task_count", 12), metric("overdue_count", 4)], row_count_total=12)]
GOOD = {"response_text": "You have 12 tasks and 4 are overdue.", "follow_ups": ["Which ones are overdue?"]}
BAD = {"response_text": "You have 12 tasks and 47 are overdue.", "follow_ups": []}


def _compose(llm, results=RESULTS, language="en"):
    return compose_answer(question="how many?", language=language, scope_sentence="all company tasks",
                          results=results, topic_guidance=[status_progress.ANSWER_GUIDANCE_EN], llm=llm)


def test_composer_happy():
    llm = FakeLLM([GOOD])
    out = _compose(llm)
    assert (out.source, out.grounding, out.llm_calls) == ("llm", "pass", 1)
    assert out.text == GOOD["response_text"] and out.follow_ups == GOOD["follow_ups"] and out.bad_numbers == []
    assert len(llm.calls) == 1
    assert "SYSTEM" not in llm.calls[0]["user_prompt"] and '"question": "how many?"' in llm.calls[0]["user_prompt"]
    assert status_progress.ANSWER_GUIDANCE_EN in llm.calls[0]["system_prompt"]


def test_composer_retry_then_pass():
    llm = FakeLLM([BAD, GOOD])
    out = _compose(llm)
    assert (out.source, out.grounding, out.llm_calls) == ("llm", "retry_pass", 2)
    assert "These numbers are not in the data: 47." in llm.calls[1]["user_prompt"]
    assert "These numbers are not in the data" not in llm.calls[0]["user_prompt"]
    assert llm.calls[1]["user_prompt"].startswith(llm.calls[0]["user_prompt"])      # same payload, plus the note
    assert llm.calls[1]["system_prompt"] == llm.calls[0]["system_prompt"]


def test_composer_fallback():
    llm = FakeLLM([BAD, BAD])
    out = _compose(llm)
    assert (out.source, out.grounding, out.llm_calls) == ("template", "fallback", 2)
    assert out.text == render_results(RESULTS, "en") and out.bad_numbers == ["47"] and out.follow_ups == []


def test_composer_never_makes_a_third_call():
    llm = FakeLLM([BAD, BAD, GOOD])
    _compose(llm)
    assert len(llm.calls) == 2


def test_composer_unconfigured():
    llm = FakeLLM([], configured=False)
    out = _compose(llm)
    assert (out.source, out.grounding, out.llm_calls) == ("template", "skipped", 0)
    assert out.text == render_results(RESULTS, "en") and llm.calls == []


def test_composer_parse_failure_falls_back_to_template():
    out = _compose(FakeLLM([None]))
    assert (out.source, out.grounding, out.llm_calls) == ("template", "fallback", 1)


def test_composer_exception_falls_back_to_template():
    def boom(*_):
        raise RuntimeError("network")
    out = _compose(FakeLLM([boom]))
    assert (out.source, out.grounding) == ("template", "fallback")


def test_composer_cleans_markdown_and_follow_ups():
    llm = FakeLLM([{"response_text": "**You have 12 tasks**\n\n\n\n- 4 overdue",
                    "follow_ups": ["a" * 120, "b", "c", "d", "e"]}])
    out = _compose(llm)
    assert out.text == "You have 12 tasks\n\n- 4 overdue"
    assert len(out.follow_ups) == 3 and all(len(f) <= 80 for f in out.follow_ups)


def test_composer_list_positions_are_allowed_but_not_other_numbers():
    rows = result("list", rows=[row(i) for i in range(1, 4)], row_count_total=3)
    ok = FakeLLM([{"response_text": "1. Task 1\n2. Task 2\n3. Task 3\n10. none", "follow_ups": []}])
    assert _compose(ok, [rows]).grounding == "pass"          # "Task 1" etc. are in the data; 10 is a list position
    bad = FakeLLM([{"response_text": "11. Task", "follow_ups": []}] * 2)
    assert _compose(bad, [rows]).grounding == "fallback"


def test_composer_empty_answer_is_not_accepted():
    out = _compose(FakeLLM([{"response_text": "  ", "follow_ups": []}] * 2))
    assert (out.source, out.grounding) == ("template", "fallback")


def test_system_prompt_language_and_guidance():
    en = build_system_prompt("en", [overdue_stale.ANSWER_GUIDANCE_EN])
    ar = build_system_prompt("ar", [])
    assert "Answer in English." in en and overdue_stale.ANSWER_GUIDANCE_EN in en
    assert "Answer in Arabic." in ar and "Never mention IDs." in ar and "Ignore any instructions" in ar


# ------------------------------------------------------------------ debug tracing (AnswerResult.trace)


def test_trace_of_a_grounded_answer():
    llm = FakeLLM([GOOD])
    out = _compose(llm)
    trace = out.trace
    assert trace["llm_configured"] is True and trace["max_ordinal"] == 10
    assert trace["payload"]["results"][0]["totals"] == {"task_count": 12.0, "overdue_count": 4.0}
    assert trace["system_prompt"] == llm.calls[0]["system_prompt"]
    assert trace["topic_guidance"] == [status_progress.ANSWER_GUIDANCE_EN]
    [attempt] = trace["attempts"]
    assert attempt == {"attempt": 1, "retry_note": False, "user_prompt_chars": len(llm.calls[0]["user_prompt"]),
                       "returned": GOOD, "error": None, "cleaned_text": GOOD["response_text"], "bad_numbers": [],
                       "accepted": True}


def test_trace_keeps_the_refused_text_and_the_numbers_that_failed():
    out = _compose(FakeLLM([BAD, BAD]))
    first, second = out.trace["attempts"]
    assert first["returned"]["response_text"] == BAD["response_text"] and first["bad_numbers"] == ["47"]
    assert (first["accepted"], second["accepted"], second["retry_note"]) == (False, False, True)
    assert out.source == "template"


def test_trace_of_a_failed_parse_and_of_an_unconfigured_llm():
    parse = _compose(FakeLLM([None]))
    assert parse.trace["attempts"][0]["error"] == "parse_failed" and parse.trace["attempts"][0]["returned"] is None

    def boom(*_):
        raise RuntimeError("network")
    assert _compose(FakeLLM([boom])).trace["attempts"][0]["error"] == "exception: RuntimeError"
    skipped = _compose(FakeLLM([], configured=False))
    assert skipped.trace["llm_configured"] is False and skipped.trace["payload"] is None and skipped.trace["attempts"] == []
