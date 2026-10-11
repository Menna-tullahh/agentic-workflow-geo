"""`understand()`: one user message → an UnderstandResult (outcome + audit events). At most 3 LLM calls."""
from __future__ import annotations

from typing import Any

from app.llm.service import LLMService
from app.modules.tasks_analyzer.models.request import (
    AnalyticsRequest,
    UnderstandContext,
    UnderstandOutcome,
    UnderstandResult,
    ValidationIssue,
)
from app.modules.tasks_analyzer.understanding.canonicalizer import canonicalize
from app.modules.tasks_analyzer.understanding.preprocess import detect_language, normalize_text
from app.modules.tasks_analyzer.understanding.prompt import (
    build_repair_prompt,
    build_system_prompt,
    build_user_prompt,
)
from app.modules.tasks_analyzer.understanding.validator import coerce_and_validate

MAX_LLM_CALLS = 3
PREVIEW_CHARS = 400


class _Run:
    """State of one `understand` call: the audit events and the LLM call counter."""

    def __init__(self, llm: LLMService, system_prompt: str) -> None:
        self.llm = llm
        self.system_prompt = system_prompt
        self.calls = 0
        self.events: list[tuple[str, dict, str]] = []
        self.attempts: list[dict] = []     # what each LLM call was given and returned (debug)

    def emit(self, event_type: str, payload: dict[str, Any], severity: str = "info") -> None:
        self.events.append((event_type, payload, severity))

    def ask(self, user_prompt: str, purpose: str = "extract") -> AnalyticsRequest | None:
        self.calls += 1
        result: Any = None
        obj: Any = None
        error: str | None = None
        try:
            result, obj = self.llm.infer_structured(
                system_prompt=self.system_prompt, user_prompt=user_prompt, output_model=AnalyticsRequest
            )
        except Exception as exc:  # the wrapper is meant not to raise; if it does, count it as a failed parse
            error = type(exc).__name__
        raw = getattr(result, "raw_text", "") or ""
        self.attempts.append({
            "attempt": self.calls, "purpose": purpose, "user_prompt": user_prompt,
            "llm_request": obj.model_dump(mode="json") if isinstance(obj, AnalyticsRequest) else None,
        })
        self.emit("understand.llm_output", {
            "attempt": self.calls,
            "sha256": getattr(result, "raw_text_sha256", "") or "",
            "preview": raw[:PREVIEW_CHARS],
            "parse_ok": obj is not None,
            "error": error or getattr(result, "error", None),
        })
        return obj if isinstance(obj, AnalyticsRequest) else None


def _outcome(kind: str, language: str, calls: int, issues: list[ValidationIssue], *, key: str | None = None,
             text: str | None = None, reason: str | None = None, request=None) -> UnderstandOutcome:
    return UnderstandOutcome(
        kind=kind, language=language, request=request, message_key=key, message_text=text,  # type: ignore[arg-type]
        out_of_scope_reason=reason, issues=issues, llm_calls=calls,
    )


def understand(text: str, ctx: UnderstandContext, llm: LLMService) -> UnderstandResult:
    clean = normalize_text(text)
    language = detect_language(clean, ctx.locale)
    run = _Run(llm, build_system_prompt())
    run.emit("understand.input", {"chars": len(clean), "language": language})

    def finish(outcome: UnderstandOutcome, defaults: list[str] | None = None) -> UnderstandResult:
        queries = len(outcome.request.queries) if outcome.request else 0
        run.emit("understand.outcome", {"kind": outcome.kind, "queries": queries, "defaults_applied": defaults or []},
                 "warning" if outcome.kind == "unavailable" else "info")
        return UnderstandResult(outcome=outcome, events=run.events, attempts=run.attempts,
                                system_prompt=run.system_prompt)

    def generic(issues: list[ValidationIssue]) -> UnderstandResult:
        return finish(_outcome("clarification", language, run.calls, issues, key="ta.clarify.generic"))

    if not llm.is_configured:
        return finish(_outcome("unavailable", language, 0, [], key="ta.error.llm_unavailable"))

    user_prompt = build_user_prompt(clean, ctx)
    obj = run.ask(user_prompt)
    if obj is None:
        obj = run.ask(user_prompt, "retry")  # one identical retry
    if obj is None:
        return generic([])

    coerced, issues, notes = coerce_and_validate(obj, ctx)
    run.emit("understand.validation", {"attempt": run.calls, "issues": [i.model_dump() for i in issues],
                                       "coercions": notes})
    if any(i.repairable for i in issues) and run.calls < MAX_LLM_CALLS:
        repair_prompt = build_repair_prompt(clean, ctx, coerced.model_dump_json(), [i for i in issues if i.repairable])
        repaired = run.ask(repair_prompt, "repair")
        if repaired is None:
            return generic(issues)
        coerced, issues, notes = coerce_and_validate(repaired, ctx)
        run.emit("understand.validation", {"attempt": run.calls, "issues": [i.model_dump() for i in issues],
                                           "coercions": notes})
    if any(i.repairable for i in issues):
        return generic(issues)

    if coerced.out_of_scope:
        reason = coerced.out_of_scope_reason or "other"
        return finish(_outcome("out_of_scope", language, run.calls, issues, key=f"ta.oos.{reason}", reason=reason))
    if coerced.needs_clarification:
        question = (coerced.clarification_question or "").strip()
        if question:
            return finish(_outcome("clarification", language, run.calls, issues, text=question))
        return generic(issues)
    if any(i.code == "detail_needs_target" for i in issues):
        return finish(_outcome("clarification", language, run.calls, issues, key="ta.clarify.which_task_missing"))

    request = canonicalize(coerced, ctx, language=language, source_text=clean)
    defaults = sorted({code for query in request.queries for code in query.defaults_applied})
    return finish(_outcome("analytics", language, run.calls, issues, request=request), defaults)
