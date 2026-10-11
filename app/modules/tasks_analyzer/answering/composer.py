"""Compose the final answer: LLM text if it is grounded in the data, else the deterministic template."""
from __future__ import annotations

from typing import Any, Sequence

from app.llm.service import LLMService
from app.modules.tasks_analyzer.answering import grounding
from app.modules.tasks_analyzer.answering.formatting import clean_follow_ups, plain_text
from app.modules.tasks_analyzer.answering.payload import MAX_ITEMS, build_payload, payload_text
from app.modules.tasks_analyzer.answering.prompt import build_system_prompt
from app.modules.tasks_analyzer.answering.templates import render_results
from app.modules.tasks_analyzer.models.answer import AnswerOutput, AnswerResult
from app.modules.tasks_analyzer.models.result import ResultSet

MAX_LLM_CALLS = 2


def _shown_rows(results: Sequence[ResultSet]) -> int:
    return max((min(MAX_ITEMS, max(len(r.rows), len(r.subtask_rows), len(r.groups))) for r in results), default=0)


def _ask(llm: LLMService, system_prompt: str, user_prompt: str) -> tuple[AnswerOutput | None, str | None]:
    """The LLM's answer, or (None, why it is missing)."""
    try:
        _, obj = llm.infer_structured(system_prompt=system_prompt, user_prompt=user_prompt, output_model=AnswerOutput)
    except Exception as exc:  # the wrapper is meant not to raise; if it does, the template answers
        return None, f"exception: {type(exc).__name__}"
    if isinstance(obj, AnswerOutput):
        return obj, None
    return None, "parse_failed"


def _retry_note(bad: list[str], issues: list[str], results: Sequence[ResultSet]) -> str:
    """What the second attempt is told about the first one."""
    notes: list[str] = []
    if bad:
        notes.append(f"These numbers are not in the data: {', '.join(bad)}. Rewrite using only numbers from the data.")
    if "missing_figures" in issues:
        figures = "; ".join(grounding.evidence_of(results).summary)
        notes.append(f"Your answer does not state the result, but the data is not empty ({figures}). "
                     "Rewrite it and state these numbers.")
    if "yes_no_mismatch" in issues:
        notes.append("Your Yes / No is the opposite of what the data says. Rewrite it.")
    if "empty_answer" in issues:
        notes.append("Your answer was empty. Write the answer.")
    return " ".join(notes)


def compose_answer(*, question: str, language: str, scope_sentence: str, results: Sequence[ResultSet],
                   topic_guidance: Sequence[str], llm: LLMService) -> AnswerResult:
    # `trace` is what the debug view shows: the data the LLM saw, what it returned each time, and why it was refused.
    trace: dict[str, Any] = {"llm_configured": bool(llm.is_configured), "payload": None, "system_prompt": None,
                             "topic_guidance": list(topic_guidance), "max_ordinal": None, "attempts": []}

    def template(grounding_state: Any, calls: int, bad: list[str], issues: list[str]) -> AnswerResult:
        return AnswerResult(text=render_results(results, language), follow_ups=[], source="template",
                            grounding=grounding_state, llm_calls=calls, bad_numbers=bad, issues=issues, trace=trace)

    if not llm.is_configured:
        return template("skipped", 0, [], [])

    payload = build_payload(question=question, language=language, scope_sentence=scope_sentence, results=results)
    payload_json = payload_text(payload)
    system_prompt = build_system_prompt(language, topic_guidance)
    max_ordinal = max(10, _shown_rows(results))
    trace.update(payload=payload, system_prompt=system_prompt, max_ordinal=max_ordinal)

    calls = 0
    bad: list[str] = []
    issues: list[str] = []
    user_prompt = payload_json
    while calls < MAX_LLM_CALLS:
        calls += 1
        output, missing = _ask(llm, system_prompt, user_prompt)
        attempt: dict[str, Any] = {"attempt": calls, "retry_note": calls > 1, "user_prompt_chars": len(user_prompt),
                                   "returned": None, "error": missing, "cleaned_text": None, "bad_numbers": [],
                                   "issues": [], "accepted": False}
        trace["attempts"].append(attempt)
        if output is None:
            return template("fallback", calls, bad, issues)
        text = plain_text(output.response_text)
        if text:
            bad = grounding.check(text, payload_json, max_ordinal=max_ordinal)
            issues = grounding.check_claims(text, results)
        else:
            bad, issues = [], ["empty_answer"]
        attempt.update(returned={"response_text": output.response_text, "follow_ups": list(output.follow_ups)},
                       cleaned_text=text, bad_numbers=list(bad), issues=list(issues), accepted=not bad and not issues)
        if not bad and not issues:
            return AnswerResult(text=text, follow_ups=clean_follow_ups(output.follow_ups), source="llm",
                                grounding="pass" if calls == 1 else "retry_pass", llm_calls=calls, bad_numbers=[],
                                trace=trace)
        user_prompt = payload_json + "\n\n" + _retry_note(bad, issues, results)
    return template("fallback", calls, bad, issues)
