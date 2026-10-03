"""The tasks analyzer graph: understand → resolve → run (plan + execute + compute) → answer.

Every node can end the graph early with a final message. The nodes only return NEW values (the orchestrator state
merges them; `audit_log` has an append reducer)."""
from __future__ import annotations

import functools
from typing import Any, Callable, Mapping

from langgraph.graph import END, START, StateGraph

from app.integrations.taskmgmt import TaskMgmtClient
from app.integrations.taskmgmt.errors import TaskMgmtAuthError, TaskMgmtBadRequest, TaskMgmtUnavailable
from app.llm.service import LLMService
from app.modules.tasks_analyzer.answering.composer import compose_answer
from app.modules.tasks_analyzer.answering.templates import render_message
from app.modules.tasks_analyzer.clock import Clock
from app.modules.tasks_analyzer.compute.pipeline import run_all
from app.modules.tasks_analyzer.execution.executor import ExecutionError, Executor
from app.modules.tasks_analyzer.models.request import CanonicalRequest, UnderstandContext
from app.modules.tasks_analyzer.models.resolved import ResolvedRequest
from app.modules.tasks_analyzer.models.result import ResultSet
from app.modules.tasks_analyzer.planning.planner import plan
from app.modules.tasks_analyzer.planning.preview import plan_preview
from app.modules.tasks_analyzer.resolution.directory import EntityDirectory
from app.modules.tasks_analyzer.resolution.resolver import ResolveContext, resolve
from app.modules.tasks_analyzer.semantic.definitions import Thresholds
from app.modules.tasks_analyzer.semantic.roles import scope_for, scope_sentence
from app.modules.tasks_analyzer.topics import overdue_stale, status_progress
from app.modules.tasks_analyzer.understanding.extractor import understand
from app.modules.tasks_analyzer.understanding.preprocess import detect_language, normalize_text
from app.orchestrator.contracts import ResultEnvelope, TasksAnalyzerCommand
from app.orchestrator.state import OrchestratorState, audit_event

ClientFactory = Callable[[Mapping[str, Any]], TaskMgmtClient]     # receives state["context"]

UNDERSTAND = "tasks_analyzer.understand"
RESOLVE = "tasks_analyzer.resolve"
RUN = "tasks_analyzer.run"
ANSWER = "tasks_analyzer.answer"
END_NODE = "__end__"

DEFAULT_TIMEZONE = "Africa/Cairo"
_GUIDANCE = {"status_progress": status_progress.ANSWER_GUIDANCE_EN, "overdue_stale": overdue_stale.ANSWER_GUIDANCE_EN}


# --- helpers ------------------------------------------------------------------------------------------------------

def user_text_of(state: OrchestratorState) -> str:
    payload = (state.get("command") or {}).get("payload") or {}
    return TasksAnalyzerCommand.model_validate(payload).user_text


def _context(state: OrchestratorState) -> Mapping[str, Any]:
    return state.get("context") or {}


def _analysis(state: OrchestratorState) -> dict[str, Any]:
    return dict(state.get("tasks_analysis") or {})


def _language(state: OrchestratorState) -> str:
    stored = _analysis(state).get("language")
    if stored in ("en", "ar"):
        return stored
    try:
        text = normalize_text(user_text_of(state))
    except Exception:
        text = ""
    return detect_language(text, _context(state).get("locale"))


def _events(node: str, events: list[tuple[str, dict, str]]) -> list:
    return [audit_event(node, event_type, payload, severity) for event_type, payload, severity in events]


def envelope(kind: str, language: str, *, reason: str | None = None, options: list | None = None,
             request: dict | None = None, results: list | None = None, entities: list | None = None,
             answer: dict | None = None, debug: dict | None = None) -> dict:
    return ResultEnvelope(ok=kind != "error", message=f"tasks_analyzer.{kind}", data={
        "kind": kind, "language": language, "reason": reason, "options": options or [], "request": request,
        "results": results or [], "entities": entities or [], "answer": answer, "debug": debug,
    }).model_dump()


def final(node: str, state: OrchestratorState, kind: str, text: str, *, language: str | None = None,
          reason: str | None = None, events: list | None = None, analysis: dict | None = None,
          **envelope_fields: Any) -> dict[str, Any]:
    """Ends the graph with a message."""
    out: dict[str, Any] = {
        "response_text": text,
        "result": envelope(kind, language or _language(state), reason=reason, **envelope_fields),
        "next_tasks_analyzer_node": END_NODE,
        "audit_log": list(events or []),
    }
    if analysis is not None:
        out["tasks_analysis"] = analysis
    return out


def error_delta(node: str, state: OrchestratorState, key: str, *, events: list | None = None,
                exc: BaseException | None = None) -> dict[str, Any]:
    language = _language(state)
    extra = [audit_event(node, "error", {"reason": key, **({"exception": type(exc).__name__} if exc else {})},
                         "error")]
    return final(node, state, "error", render_message(key, language), reason=key, events=(events or []) + extra,
                 language=language)


def _error_key(exc: BaseException) -> str | None:
    if isinstance(exc, TaskMgmtAuthError):
        return "ta.error.no_access"
    if isinstance(exc, TaskMgmtUnavailable):
        return "ta.error.unavailable"
    if isinstance(exc, TaskMgmtBadRequest):
        return "ta.error.bad_request"
    if isinstance(exc, ExecutionError):
        return f"ta.error.{exc.kind}"
    return None


def safe_node(node: str):
    """The runner never raises: a known service error becomes its message, anything else `ta.error.unexpected`
    (only the exception type is logged)."""
    def decorate(fn: Callable[[OrchestratorState], dict[str, Any]]):
        @functools.wraps(fn)
        def wrapper(state: OrchestratorState) -> dict[str, Any]:
            try:
                return fn(state)
            except Exception as exc:  # noqa: BLE001 - this is the boundary
                return error_delta(node, state, _error_key(exc) or "ta.error.unexpected", exc=exc)
        return wrapper
    return decorate


# --- graph --------------------------------------------------------------------------------------------------------

def build_graph(*, llm_understand: LLMService, llm_answer: LLMService, settings: Any,
                client_factory: ClientFactory, clock: Clock):
    week_start = str(getattr(settings, "tasks_week_start", "sunday"))

    @safe_node(UNDERSTAND)
    def understand_node(state: OrchestratorState) -> dict[str, Any]:
        ctx = _context(state)
        text = user_text_of(state)
        role_scope = scope_for(ctx.get("role"))
        language = detect_language(normalize_text(text), ctx.get("locale"))
        if role_scope.scope == "none":       # no access: no LLM call, no HTTP call
            key = "ta.limit.role_no_access"
            return final(UNDERSTAND, state, "limitation", render_message(key, language), reason=key,
                         language=language, events=[audit_event(UNDERSTAND, "understand.role_blocked",
                                                                {"role": role_scope.role}, "warning")])
        uctx = UnderstandContext(now=clock.now(), timezone=ctx.get("timezone") or DEFAULT_TIMEZONE,
                                 locale=str(ctx.get("locale") or ""), role_scope=role_scope, week_start=week_start)
        res = understand(text, uctx, llm_understand)
        outcome, events = res.outcome, _events(UNDERSTAND, res.events)
        analysis = {"language": outcome.language, "understand": outcome.model_dump(mode="json")}
        if outcome.kind != "analytics":
            message = outcome.message_text or render_message(outcome.message_key or "ta.error.unexpected",
                                                             outcome.language)
            return final(UNDERSTAND, state, outcome.kind, message, reason=outcome.message_key,
                         language=outcome.language, events=events, analysis=analysis)
        return {"tasks_analysis": analysis, "next_tasks_analyzer_node": RESOLVE, "audit_log": events}

    @safe_node(RESOLVE)
    def resolve_node(state: OrchestratorState) -> dict[str, Any]:
        ctx = _context(state)
        analysis = _analysis(state)
        language = analysis["language"]
        canonical = CanonicalRequest.model_validate(analysis["understand"]["request"])
        directory = EntityDirectory(client_factory(ctx), max_site_calls=int(getattr(settings, "tasks_max_site_calls", 30)))
        rctx = ResolveContext(
            now=clock.now(), timezone=ctx.get("timezone") or DEFAULT_TIMEZONE, user_id=str(ctx.get("user_id") or ""),
            employer_id=str(ctx.get("employer_id") or ""), role_scope=scope_for(ctx.get("role")), week_start=week_start,
            thresholds=Thresholds(stale_after_days=int(getattr(settings, "tasks_stale_default_days", 14)),
                                  due_soon_hours=int(getattr(settings, "tasks_due_soon_hours", 48))),
            entity_min_score=float(getattr(settings, "tasks_entity_match_min_score", 0.72)))
        outcome = resolve(canonical, rctx, directory)
        event = audit_event(RESOLVE, "resolve.outcome", {
            "status": outcome.status, "key": outcome.message_key, "field": outcome.field,
            "options": len(outcome.options), "sites_calls": getattr(directory, "calls_made", None)})
        if outcome.status != "ok":
            key = outcome.message_key or "ta.error.unexpected"
            kind = "limitation" if outcome.status == "limitation" else "clarification"
            text = render_message(key, language, **outcome.message_params, options=outcome.options)
            return final(RESOLVE, state, kind, text, reason=key, language=language, events=[event],
                         options=[o.model_dump(mode="json") for o in outcome.options], analysis=analysis)
        assert outcome.request is not None
        analysis["resolved"] = outcome.request.model_dump(mode="json")
        return {"tasks_analysis": analysis, "next_tasks_analyzer_node": RUN, "audit_log": [event]}

    @safe_node(RUN)
    def run_node(state: OrchestratorState) -> dict[str, Any]:
        ctx = _context(state)
        analysis = _analysis(state)
        resolved = ResolvedRequest.model_validate(analysis["resolved"])
        execution_plan = plan(resolved, settings=settings)
        preview = plan_preview(execution_plan)
        executor = Executor(client_factory(ctx), settings=settings, clock=clock, timezone=resolved.timezone)
        plan_event = audit_event(RUN, "run.plan", {"plan_preview": preview})
        try:
            results = run_all(resolved, execution_plan, executor, settings=settings, clock=clock)
        except ExecutionError as exc:
            key = f"ta.error.{exc.kind}"
            return error_delta(RUN, state, key, events=[plan_event], exc=exc)
        analysis.update({
            "results": [r.model_dump(mode="json") for r in results], "plan_preview": preview,
            "calls_made": executor.calls_made, "elapsed_ms": executor.elapsed_ms})
        codes = sorted({c.code for r in results for c in r.caveats})
        done = audit_event(RUN, "run.done", {"calls_made": executor.calls_made, "elapsed_ms": executor.elapsed_ms,
                                             "caveats": codes, "results": len(results)})
        return {"tasks_analysis": analysis, "next_tasks_analyzer_node": ANSWER, "audit_log": [plan_event, done]}

    @safe_node(ANSWER)
    def answer_node(state: OrchestratorState) -> dict[str, Any]:
        ctx = _context(state)
        analysis = _analysis(state)
        language = analysis["language"]
        results = [ResultSet.model_validate(r) for r in analysis["results"]]
        resolved = ResolvedRequest.model_validate(analysis["resolved"])
        topics = list(dict.fromkeys(r.topic for r in results))
        answer = compose_answer(
            question=user_text_of(state), language=language,
            scope_sentence=scope_sentence(scope_for(ctx.get("role")), language), results=results,
            topic_guidance=[_GUIDANCE[t] for t in topics if t in _GUIDANCE], llm=llm_answer)
        debug = None
        if getattr(settings, "tasks_analyzer_debug", False):
            debug = {"plan_preview": analysis.get("plan_preview", []), "calls_made": analysis.get("calls_made"),
                     "elapsed_ms": analysis.get("elapsed_ms")}
        event = audit_event(ANSWER, "answer.done", {
            "source": answer.source, "grounding": answer.grounding, "llm_calls": answer.llm_calls,
            "bad_numbers": answer.bad_numbers, "chars": len(answer.text)},
            "warning" if answer.grounding == "fallback" else "info")
        request = (analysis.get("understand") or {}).get("request")
        return final(ANSWER, state, "analytics", answer.text, language=language, events=[event], analysis=analysis,
                     request=request, results=analysis["results"],
                     entities=[e.model_dump(mode="json") for e in resolved.entities],
                     answer={"source": answer.source, "grounding": answer.grounding, "follow_ups": answer.follow_ups},
                     debug=debug)

    graph = StateGraph(OrchestratorState)
    graph.add_node(UNDERSTAND, understand_node)
    graph.add_node(RESOLVE, resolve_node)
    graph.add_node(RUN, run_node)
    graph.add_node(ANSWER, answer_node)
    graph.add_edge(START, UNDERSTAND)

    def route(next_node: str):
        def choose(state: OrchestratorState) -> str:
            return next_node if state.get("next_tasks_analyzer_node") == next_node else END
        return choose

    for source, target in ((UNDERSTAND, RESOLVE), (RESOLVE, RUN), (RUN, ANSWER)):
        graph.add_conditional_edges(source, route(target), {target: target, END: END})
    graph.add_edge(ANSWER, END)
    return graph.compile()

