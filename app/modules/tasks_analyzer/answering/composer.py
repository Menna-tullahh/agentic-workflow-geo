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


def _ask(llm: LLMService, system_prompt: str, user_prompt: str) -> AnswerOutput | None:
    try:
        _, obj = llm.infer_structured(system_prompt=system_prompt, user_prompt=user_prompt, output_model=AnswerOutput)
    except Exception:  # the wrapper is meant not to raise; if it does, the template answers
        return None
    return obj if isinstance(obj, AnswerOutput) else None


def compose_answer(*, question: str, language: str, scope_sentence: str, results: Sequence[ResultSet],
                   topic_guidance: Sequence[str], llm: LLMService) -> AnswerResult:
    def template(grounding_state: Any, calls: int, bad: list[str]) -> AnswerResult:
        return AnswerResult(text=render_results(results, language), follow_ups=[], source="template",
                            grounding=grounding_state, llm_calls=calls, bad_numbers=bad)

    if not llm.is_configured:
        return template("skipped", 0, [])

    payload = build_payload(question=question, language=language, scope_sentence=scope_sentence, results=results)
    payload_json = payload_text(payload)
    system_prompt = build_system_prompt(language, topic_guidance)
    max_ordinal = max(10, _shown_rows(results))

    calls = 0
    bad: list[str] = []
    user_prompt = payload_json
    while calls < MAX_LLM_CALLS:
        calls += 1
        output = _ask(llm, system_prompt, user_prompt)
        if output is None:
            return template("fallback", calls, bad)
        text = plain_text(output.response_text)
        bad = grounding.check(text, payload_json, max_ordinal=max_ordinal) if text else ["(empty answer)"]
        if not bad:
            return AnswerResult(text=text, follow_ups=clean_follow_ups(output.follow_ups), source="llm",
                                grounding="pass" if calls == 1 else "retry_pass", llm_calls=calls, bad_numbers=[])
        user_prompt = (f"{payload_json}\n\nThese numbers are not in the data: {', '.join(bad)}. "
                       "Rewrite using only numbers from the data.")
    return template("fallback", calls, bad)
