"""The tasks analyzer graph: understand → resolve → run (plan + execute + compute) → answer.

An export request ("export this as pdf") skips all of that and goes straight to `export`, which snapshots the
conversation's analytics history (filled by `answer`) for the PDF download.

Every node can end the graph early with a final message. The nodes only return NEW values (the orchestrator state
merges them; `audit_log` has an append reducer).

With `TASKS_ANALYZER_DEBUG` on, every node also adds a section to a `DebugTrace` and the final envelope carries it as
`data.debug` (see debug_report.py). With it off nothing is collected and `data.debug` is None."""
from __future__ import annotations

import functools
import logging
import time
from typing import Any, Callable, Mapping

from langgraph.graph import END, START, StateGraph

from app.integrations.taskmgmt import TaskMgmtClient
from app.integrations.taskmgmt.errors import TaskMgmtAuthError, TaskMgmtBadRequest, TaskMgmtUnavailable
from app.llm.service import LLMService
from app.modules.tasks_analyzer.answering.composer import compose_answer
from app.modules.tasks_analyzer.answering.templates import render_message
from app.modules.tasks_analyzer.clock import Clock
from app.modules.tasks_analyzer.compute.pipeline import run_all
from app.modules.tasks_analyzer.debug_report import (
    DebugTrace,
    answer_section,
    compute_section,
    error_section,
    execution_section,
    ms_since,
    plan_section,
    request_section,
    resolution_failed_section,
    resolution_section,
    understanding_section,
)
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
from app.modules.tasks_analyzer.tracing import CallLog
from app.modules.tasks_analyzer.reporting import history_entry
from app.modules.tasks_analyzer.understanding.export_intent import is_export_request
from app.modules.tasks_analyzer.understanding.extractor import understand
from app.modules.tasks_analyzer.understanding.preprocess import detect_language, normalize_text
from app.orchestrator.contracts import ResultEnvelope, TasksAnalyzerCommand
from app.orchestrator.state import OrchestratorState, audit_event
from app.reporting.exporter import create_export, parse_scope
from app.reporting.history import append_entry, load_entries
from app.reporting.store import ExportStore

logger = logging.getLogger(__name__)

ClientFactory = Callable[[Mapping[str, Any]], TaskMgmtClient]     # receives state["context"]

UNDERSTAND = "tasks_analyzer.understand"
RESOLVE = "tasks_analyzer.resolve"
RUN = "tasks_analyzer.run"
ANSWER = "tasks_analyzer.answer"
EXPORT = "tasks_analyzer.export"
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
             answer: dict | None = None, export: dict | None = None, debug: dict | None = None) -> dict:
    return ResultEnvelope(ok=kind != "error", message=f"tasks_analyzer.{kind}", data={
        "kind": kind, "language": language, "reason": reason, "options": options or [], "request": request,
        "results": results or [], "entities": entities or [], "answer": answer, "export": export, "debug": debug,
    }).model_dump()


def error_delta(node: str, state: OrchestratorState, key: str, *, events: list | None = None,
                exc: BaseException | None = None) -> dict[str, Any]:
    """A bare error ending (no debug view). Used by the runner as its last line of defence."""
    language = _language(state)
    event = audit_event(node, "error", {"reason": key, **({"exception": type(exc).__name__} if exc else {})}, "error")
    return {
        "response_text": render_message(key, language),
        "result": envelope("error", language, reason=key),
        "next_tasks_analyzer_node": END_NODE,
        "audit_log": [*(events or []), event],
    }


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


# --- the nodes ----------------------------------------------------------------------------------------------------

class _Nodes:
    def __init__(self, *, llm_understand: LLMService, llm_answer: LLMService, settings: Any,
                 client_factory: ClientFactory, clock: Clock, export_store: ExportStore | None) -> None:
        self.llm_understand = llm_understand
        self.llm_answer = llm_answer
        self.settings = settings
        self.client_factory = client_factory
        self.clock = clock
        self.export_store = export_store
        self.history_limit = int(getattr(settings, "analytics_history_limit", 10))
        self.history_max_rows = int(getattr(settings, "analytics_history_max_rows", 50))
        self.week_start = str(getattr(settings, "tasks_week_start", "sunday"))
        self.thresholds = Thresholds(stale_after_days=int(getattr(settings, "tasks_stale_default_days", 14)),
                                     due_soon_hours=int(getattr(settings, "tasks_due_soon_hours", 48)))

    # ---- plumbing shared by the nodes

    def guarded(self, node: str, fn: Callable[[OrchestratorState, DebugTrace], dict[str, Any]]):
        """The runner never raises: a known service error becomes its message, anything else `ta.error.unexpected`
        (the audit event carries only the exception type)."""
        @functools.wraps(fn)
        def wrapper(state: OrchestratorState) -> dict[str, Any]:
            trace = DebugTrace.load(state, self.settings)
            trace.start(node)
            try:
                return fn(state, trace)
            except Exception as exc:  # noqa: BLE001 - this is the boundary
                return self.error(node, state, trace, exc)
        return wrapper

    def models(self) -> dict[str, Any]:
        return {"understand": getattr(self.llm_understand, "model", None),
                "answer": getattr(self.llm_answer, "model", None)}

    def observed(self, client: Any, stage: str, trace: DebugTrace) -> CallLog | None:
        """Debug only: records every HTTP attempt the client makes."""
        if not trace.enabled:
            return None
        log = CallLog(stage)
        observe = getattr(client, "observe", None)
        if observe is not None:
            observe(log.on_http)
        return log

    @staticmethod
    def describe(client: Any) -> dict[str, Any] | None:
        describe = getattr(client, "describe", None)
        return describe() if describe is not None else None

    def final(self, node: str, state: OrchestratorState, trace: DebugTrace, kind: str, text: str, *,
              language: str | None = None, reason: str | None = None, events: list | None = None,
              analysis: dict | None = None, state_memory: dict | None = None,
              **envelope_fields: Any) -> dict[str, Any]:
        """Ends the graph with a message (and, in debug mode, the whole debug view). `state_memory`, when given, is
        the WHOLE new memory (the orchestrator state has no reducer for it)."""
        language = language or _language(state)
        events = list(events or [])
        trace.finish({"analytics": "done", "export": "done", "error": "error"}.get(kind, "stopped"))
        debug = trace.build(
            question=user_text_of(state), kind=kind, reason=reason, language=language, finished_in=node,
            audit=[*(state.get("audit_log") or []), *events], settings=self.settings, models=self.models())
        out: dict[str, Any] = {
            "response_text": text,
            "result": envelope(kind, language, reason=reason, debug=debug, **envelope_fields),
            "next_tasks_analyzer_node": END_NODE,
            "audit_log": events,
        }
        if analysis is not None:
            out["tasks_analysis"] = {k: v for k, v in analysis.items() if k != "debug"}   # the debug view is in `result`
        if state_memory is not None:
            out["state_memory"] = state_memory
        return out

    def proceed(self, trace: DebugTrace, analysis: dict[str, Any], next_node: str, events: list) -> dict[str, Any]:
        """Hands over to the next node, passing the debug data along."""
        trace.finish("continue")
        if trace.enabled:
            analysis["debug"] = trace.export()
        return {"tasks_analysis": analysis, "next_tasks_analyzer_node": next_node, "audit_log": events}

    def error(self, node: str, state: OrchestratorState, trace: DebugTrace, exc: BaseException, *,
              key: str | None = None, events: list | None = None, step: str | None = None) -> dict[str, Any]:
        key = key or _error_key(exc) or "ta.error.unexpected"
        language = _language(state)
        trace.put("error", lambda: error_section(exc, node=node, step=step))
        event = audit_event(node, "error", {"reason": key, "exception": type(exc).__name__}, "error")
        return self.final(node, state, trace, "error", render_message(key, language), reason=key, language=language,
                          events=[*(events or []), event])

    # ---- understand (P03)

    def understand(self, state: OrchestratorState, trace: DebugTrace) -> dict[str, Any]:
        ctx = _context(state)
        text = user_text_of(state)
        role_scope = scope_for(ctx.get("role"))
        language = detect_language(normalize_text(text), ctx.get("locale"))
        now = self.clock.now()
        timezone = ctx.get("timezone") or DEFAULT_TIMEZONE
        trace.put("request", lambda: request_section(
            text=text, ctx=ctx, role_scope=role_scope, now=now, timezone=timezone, week_start=self.week_start,
            stale_after_days=self.thresholds.stale_after_days, due_soon_hours=self.thresholds.due_soon_hours))
        if role_scope.scope == "none":       # no access: no LLM call, no HTTP call
            key = "ta.limit.role_no_access"
            return self.final(UNDERSTAND, state, trace, "limitation", render_message(key, language), reason=key,
                              language=language, events=[audit_event(UNDERSTAND, "understand.role_blocked",
                                                                     {"role": role_scope.role}, "warning")])
        uctx = UnderstandContext(now=now, timezone=timezone, locale=str(ctx.get("locale") or ""),
                                 role_scope=role_scope, week_start=self.week_start)
        res = understand(text, uctx, self.llm_understand)
        outcome, events = res.outcome, _events(UNDERSTAND, res.events)
        trace.put("understanding", lambda: understanding_section(
            res, model=getattr(self.llm_understand, "model", None), locale=uctx.locale, include_prompt=trace.prompts))
        analysis = {"language": outcome.language, "understand": outcome.model_dump(mode="json")}
        if outcome.kind != "analytics":
            message = outcome.message_text or render_message(outcome.message_key or "ta.error.unexpected",
                                                             outcome.language)
            return self.final(UNDERSTAND, state, trace, outcome.kind, message, reason=outcome.message_key,
                              language=outcome.language, events=events, analysis=analysis)
        return self.proceed(trace, analysis, RESOLVE, events)

    # ---- resolve (P04)

    def resolve(self, state: OrchestratorState, trace: DebugTrace) -> dict[str, Any]:
        ctx = _context(state)
        analysis = _analysis(state)
        language = analysis["language"]
        canonical = CanonicalRequest.model_validate(analysis["understand"]["request"])
        client = self.client_factory(ctx)
        log = self.observed(client, "resolve", trace)
        directory = EntityDirectory(client, max_site_calls=int(getattr(self.settings, "tasks_max_site_calls", 30)))
        rctx = ResolveContext(
            now=self.clock.now(), timezone=ctx.get("timezone") or DEFAULT_TIMEZONE,
            user_id=str(ctx.get("user_id") or ""), employer_id=str(ctx.get("employer_id") or ""),
            role_scope=scope_for(ctx.get("role")), week_start=self.week_start, thresholds=self.thresholds,
            entity_min_score=float(getattr(self.settings, "tasks_entity_match_min_score", 0.72)))
        try:
            outcome = resolve(canonical, rctx, directory)
        except Exception:
            trace.put("resolution", lambda: resolution_failed_section(
                log, directory_calls=directory.calls_made, client=self.describe(client)))
            raise
        trace.put("resolution", lambda: resolution_section(
            outcome, log, directory_calls=directory.calls_made, client=self.describe(client)))
        event = audit_event(RESOLVE, "resolve.outcome", {
            "status": outcome.status, "key": outcome.message_key, "field": outcome.field,
            "options": len(outcome.options), "sites_calls": getattr(directory, "calls_made", None)})
        if outcome.status != "ok":
            key = outcome.message_key or "ta.error.unexpected"
            kind = "limitation" if outcome.status == "limitation" else "clarification"
            text = render_message(key, language, **outcome.message_params, options=outcome.options)
            return self.final(RESOLVE, state, trace, kind, text, reason=key, language=language, events=[event],
                              options=[o.model_dump(mode="json") for o in outcome.options], analysis=analysis)
        assert outcome.request is not None
        analysis["resolved"] = outcome.request.model_dump(mode="json")
        return self.proceed(trace, analysis, RUN, [event])

    # ---- run: plan (P05) + execute (P06) + compute (P07)

    def run(self, state: OrchestratorState, trace: DebugTrace) -> dict[str, Any]:
        ctx = _context(state)
        analysis = _analysis(state)
        resolved = ResolvedRequest.model_validate(analysis["resolved"])
        planning = time.perf_counter()
        execution_plan = plan(resolved, settings=self.settings)
        preview = plan_preview(execution_plan)
        plan_ms = ms_since(planning)
        trace.put("plan", lambda: plan_section(execution_plan, preview, elapsed_ms=plan_ms))
        client = self.client_factory(ctx)
        log = self.observed(client, "run", trace)
        executor = Executor(client, settings=self.settings, clock=self.clock, timezone=resolved.timezone, log=log)
        records: list[dict] | None = [] if trace.enabled else None
        plan_event = audit_event(RUN, "run.plan", {"plan_preview": preview})
        results: list[ResultSet] = []
        failure: ExecutionError | None = None
        try:
            results = run_all(resolved, execution_plan, executor, settings=self.settings, clock=self.clock,
                              trace=records)
        except ExecutionError as exc:
            failure = exc
        finally:   # also on failure: the calls that were made are the clue
            if trace.enabled and log is not None and records is not None:
                trace.put("execution", lambda: execution_section(
                    log, client=self.describe(client), settings=self.settings, executor_ms=executor.elapsed_ms,
                    logical_calls_made=executor.calls_made))
                trace.put("compute", lambda: compute_section(records, results))
        if failure is not None:
            return self.error(RUN, state, trace, failure, key=f"ta.error.{failure.kind}", events=[plan_event],
                              step="execute")
        analysis.update({
            "results": [r.model_dump(mode="json") for r in results], "plan_preview": preview,
            "calls_made": executor.calls_made, "elapsed_ms": executor.elapsed_ms})
        codes = sorted({c.code for r in results for c in r.caveats})
        done = audit_event(RUN, "run.done", {"calls_made": executor.calls_made, "elapsed_ms": executor.elapsed_ms,
                                             "caveats": codes, "results": len(results)})
        return self.proceed(trace, analysis, ANSWER, [plan_event, done])

    # ---- answer (P08)

    def answer(self, state: OrchestratorState, trace: DebugTrace) -> dict[str, Any]:
        ctx = _context(state)
        analysis = _analysis(state)
        language = analysis["language"]
        results = [ResultSet.model_validate(r) for r in analysis["results"]]
        resolved = ResolvedRequest.model_validate(analysis["resolved"])
        topics = list(dict.fromkeys(r.topic for r in results))
        scope_text = scope_sentence(scope_for(ctx.get("role")), language)
        answer = compose_answer(
            question=user_text_of(state), language=language, scope_sentence=scope_text, results=results,
            topic_guidance=[_GUIDANCE[t] for t in topics if t in _GUIDANCE], llm=self.llm_answer)
        trace.put("answer", lambda: answer_section(
            answer, scope_text=scope_text,
            model=getattr(self.llm_answer, "model", None) if self.llm_answer.is_configured else None))
        event = audit_event(ANSWER, "answer.done", {
            "source": answer.source, "grounding": answer.grounding, "llm_calls": answer.llm_calls,
            "bad_numbers": answer.bad_numbers, "issues": answer.issues, "chars": len(answer.text)},
            "warning" if answer.grounding == "fallback" else "info")
        request = (analysis.get("understand") or {}).get("request")
        return self.final(ANSWER, state, trace, "analytics", answer.text, language=language, events=[event],
                          analysis=analysis, request=request, results=analysis["results"],
                          entities=[e.model_dump(mode="json") for e in resolved.entities],
                          answer={"source": answer.source, "grounding": answer.grounding,
                                  "follow_ups": answer.follow_ups},
                          state_memory=self.remember(state, language, answer.text, results))

    def remember(self, state: OrchestratorState, language: str, text: str, results: list[ResultSet]) -> dict | None:
        """The memory with this answer added to the analytics history (for the PDF export), or None to leave the
        memory alone. Never raises: the history must not cost the user an answer."""
        try:
            entry = history_entry(question=user_text_of(state), language=language, answer_text=text, results=results,
                                  asked_at=self.clock.now().isoformat(), max_rows=self.history_max_rows)
            return append_entry(state.get("state_memory") or {}, entry, limit=self.history_limit)
        except Exception:  # noqa: BLE001
            logger.exception("tasks_analyzer: could not add the answer to the analytics history")
            return None

    # ---- export (P14): the conversation's analytics → a PDF snapshot (no LLM, no Task Management call)

    def export(self, state: OrchestratorState, trace: DebugTrace) -> dict[str, Any]:
        ctx = _context(state)
        text = user_text_of(state)
        language = detect_language(normalize_text(text), ctx.get("locale"))
        entries = load_entries(state.get("state_memory") or {})
        if not entries or self.export_store is None:
            key = "ta.export.empty" if not entries else "ta.export.unavailable"
            return self.final(EXPORT, state, trace, "limitation", render_message(key, language), reason=key,
                              language=language, events=[audit_event(EXPORT, "export.skipped", {"reason": key})])
        chosen = entries[-parse_scope(text, len(entries)):]
        info = create_export(
            self.export_store, chosen, employer_id=str(ctx.get("employer_id") or ""),
            user_id=str(ctx.get("user_id") or ""), language=language,
            timezone=ctx.get("timezone") or DEFAULT_TIMEZONE, now=self.clock.now(),
            ttl_hours=int(getattr(self.settings, "export_ttl_hours", 24)))
        event = audit_event(EXPORT, "export.created", {"export_id": info.export_id, "questions": info.questions,
                                                       "available": len(entries)})
        return self.final(EXPORT, state, trace, "export", render_message("ta.export.ready", language, n=info.questions),
                          language=language, events=[event], export=info.to_dict())


# --- graph --------------------------------------------------------------------------------------------------------

def build_graph(*, llm_understand: LLMService, llm_answer: LLMService, settings: Any,
                client_factory: ClientFactory, clock: Clock, export_store: ExportStore | None = None):
    nodes = _Nodes(llm_understand=llm_understand, llm_answer=llm_answer, settings=settings,
                   client_factory=client_factory, clock=clock, export_store=export_store)
    graph = StateGraph(OrchestratorState)
    graph.add_node(UNDERSTAND, nodes.guarded(UNDERSTAND, nodes.understand))
    graph.add_node(RESOLVE, nodes.guarded(RESOLVE, nodes.resolve))
    graph.add_node(RUN, nodes.guarded(RUN, nodes.run))
    graph.add_node(ANSWER, nodes.guarded(ANSWER, nodes.answer))
    graph.add_node(EXPORT, nodes.guarded(EXPORT, nodes.export))

    def entry(state: OrchestratorState) -> str:
        try:
            return EXPORT if is_export_request(user_text_of(state)) else UNDERSTAND
        except Exception:  # noqa: BLE001 - a bad command payload is reported by understand
            return UNDERSTAND

    graph.add_conditional_edges(START, entry, {EXPORT: EXPORT, UNDERSTAND: UNDERSTAND})
    graph.add_edge(EXPORT, END)

    def route(next_node: str):
        def choose(state: OrchestratorState) -> str:
            return next_node if state.get("next_tasks_analyzer_node") == next_node else END
        return choose

    for source, target in ((UNDERSTAND, RESOLVE), (RESOLVE, RUN), (RUN, ANSWER)):
        graph.add_conditional_edges(source, route(target), {target: target, END: END})
    graph.add_edge(ANSWER, END)
    return graph.compile()
