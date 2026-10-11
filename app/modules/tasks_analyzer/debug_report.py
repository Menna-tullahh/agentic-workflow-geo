"""The debug view of one request: `result.data.debug` (only when `TASKS_ANALYZER_DEBUG` is on).

Each node of the graph puts one section into a `DebugTrace` (plain JSON, carried in `state["tasks_analysis"]["debug"]`
between nodes). When the graph ends, `DebugTrace.build` arranges the sections like this:

    overview       one glance: question, outcome, timings, LLM / HTTP counts, warnings
    pipeline       the road the question took (P03 → P08), step by step, with status and time
    api_calls      EVERY call made to the backend (Task Management API), both stages, one readable line each
    request        what came in and the clock / role / thresholds used (P02, P09)
    understanding  P03: language, model, every LLM attempt (prompt, parsed request, validation), canonical request
    resolution     P04: scope, entities found, resolved queries (ids, windows), look-up calls
    plan           P05: strategy per query and the exact API calls planned
    execution      P06 + P01: logical calls, cache hits, enrichment, and EVERY HTTP request that was sent
    compute        P07: rows fetched, rows left after each filter, timings, a summary of each result
    answer         P08: data given to the LLM, every attempt and why it was refused, the final text
    settings       the effective, non-secret settings and the models used
    audit          the audit events of this request

Nothing in it is a token, a header or a raw API response. Sections of steps that were not reached are absent.
"""
from __future__ import annotations

import hashlib
import re
import time
import traceback
from datetime import datetime
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from app.core.time import utc_now_iso
from app.modules.tasks_analyzer.models.answer import AnswerResult
from app.modules.tasks_analyzer.models.plan import ExecutionPlan
from app.modules.tasks_analyzer.models.request import UnderstandResult
from app.modules.tasks_analyzer.models.resolved import ResolutionOutcome
from app.modules.tasks_analyzer.models.result import ResultSet
from app.modules.tasks_analyzer.planning.preview import ENDPOINTS, STRATEGY_LABELS
from app.modules.tasks_analyzer.semantic.roles import RoleScope, scope_sentence
from app.modules.tasks_analyzer.tracing import CallLog

SCHEMA_VERSION = 1

# step → (part, node, section that proves the step ran)
STEPS: dict[str, tuple[str, str, str]] = {
    "understand": ("P03", "tasks_analyzer.understand", "understanding"),
    "resolve": ("P04", "tasks_analyzer.resolve", "resolution"),
    "plan": ("P05", "tasks_analyzer.run", "plan"),
    "execute": ("P06", "tasks_analyzer.run", "execution"),
    "compute": ("P07", "tasks_analyzer.run", "compute"),
    "answer": ("P08", "tasks_analyzer.answer", "answer"),
}
_SECRET_WORDS = ("token", "secret", "password", "key")
_PROMPT_SECTIONS = re.compile(r"(?m)^(VOCABULARY|RULES|OUTPUT RULES|EXAMPLES)$")
LANGUAGE_RULE = "any Arabic letter → ar; only ASCII letters → en; no letters → the locale decides"


def debug_enabled(settings: Any) -> bool:
    """The debug view is on when `TASKS_ANALYZER_DEBUG` is true. `TASKS_ANALYZER_DEBUG_PROMPTS` (also show the full
    system prompt) is a debug option too, so setting only that one switches the view on instead of doing nothing."""
    return bool(getattr(settings, "tasks_analyzer_debug", False) or getattr(settings, "tasks_analyzer_debug_prompts", False))


def ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


# --------------------------------------------------------------------------- the trace carried between nodes


class DebugTrace:
    """The debug data of one request. A disabled trace ignores everything, so nodes can call it unconditionally."""

    def __init__(self, enabled: bool, data: Mapping[str, Any] | None = None, *, prompts: bool = False) -> None:
        self.enabled = enabled
        self.prompts = prompts                     # also show the full understanding system prompt
        self.data: dict[str, Any] = {}
        if enabled:
            self.data = dict(data or {})
            self.data["timeline"] = list(self.data.get("timeline", []))
        self._node: str | None = None
        self._started_at = ""
        self._t0 = 0.0
        self._finished = False

    @classmethod
    def load(cls, state: Mapping[str, Any], settings: Any) -> "DebugTrace":
        analysis = state.get("tasks_analysis") or {}
        return cls(debug_enabled(settings), analysis.get("debug"),
                   prompts=bool(getattr(settings, "tasks_analyzer_debug_prompts", False)))

    def start(self, node: str) -> None:
        self._node, self._started_at, self._t0, self._finished = node, utc_now_iso(), time.perf_counter(), False

    def put(self, section: str, value: Any) -> None:
        """Stores a section. `value` may be a callable: it is only called when debugging is on."""
        if self.enabled:
            self.data[section] = value() if callable(value) else value

    def finish(self, outcome: str) -> None:
        """Closes the current node's timeline entry (`continue`, `stopped` or `error`). Safe to call twice."""
        if self.enabled and self._node is not None and not self._finished:
            self.data["timeline"].append({"node": self._node, "started_at": self._started_at,
                                          "elapsed_ms": ms_since(self._t0), "outcome": outcome})
            self._finished = True

    def export(self) -> dict[str, Any] | None:
        """What to keep in `tasks_analysis["debug"]` for the next node."""
        return self.data if self.enabled else None

    def build(self, *, question: str, kind: str, reason: str | None, language: str, finished_in: str,
              audit: Sequence[Any], settings: Any, models: Mapping[str, Any]) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        return assemble(self.data, question=question, kind=kind, reason=reason, language=language,
                        finished_in=finished_in, audit=audit, settings=settings, models=models)


# --------------------------------------------------------------------------- sections


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("Africa/Cairo")


def request_section(*, text: str, ctx: Mapping[str, Any], role_scope: RoleScope, now: datetime, timezone: str,
                    week_start: str, stale_after_days: int, due_soon_hours: int) -> dict[str, Any]:
    authorization = str((ctx.get("auth") or {}).get("authorization") or "")
    return {
        "message": text,
        "context": {key: ctx.get(key) for key in ("user_id", "employer_id", "role", "timezone", "locale")},
        "role": {"canonical": role_scope.role, "scope": role_scope.scope, "user_is_assignee": role_scope.user_is_assignee,
                 "statement": scope_sentence(role_scope, "en")},
        "clock": {"now_utc": now.isoformat(), "now_local": now.astimezone(_zone(timezone)).isoformat(),
                  "timezone": timezone, "week_start": week_start},
        "thresholds": {"stale_after_days": stale_after_days, "due_soon_hours": due_soon_hours},
        # the token itself is never shown, only whether one came in and how it was written
        "authorization": {"present": bool(authorization),
                          "incoming_bearer_prefix": authorization.lower().startswith("bearer ")},
    }


def _prompt_sections(text: str) -> list[dict[str, Any]]:
    marks = [(m.start(), m.group(1)) for m in _PROMPT_SECTIONS.finditer(text)]
    starts = [(0, "ROLE"), *marks]
    out = []
    for index, (start, title) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(text)
        out.append({"title": title, "chars": end - start})
    return out


def understanding_section(res: UnderstandResult, *, model: str | None, locale: str, include_prompt: bool) -> dict[str, Any]:
    outcome = res.outcome
    events: dict[int, dict[str, Any]] = {}
    for event_type, payload, _severity in res.events:
        if event_type == "understand.llm_output":
            events.setdefault(payload["attempt"], {})["llm_output"] = {
                key: payload.get(key) for key in ("sha256", "preview", "parse_ok", "error")}
        elif event_type == "understand.validation":
            events.setdefault(payload["attempt"], {})["validation"] = {
                "issues": payload.get("issues", []), "coercions": payload.get("coercions", [])}
    attempts = []
    for attempt in res.attempts:
        seen = events.get(attempt["attempt"], {})
        attempts.append({
            "attempt": attempt["attempt"], "purpose": attempt["purpose"], "user_prompt": attempt["user_prompt"],
            "llm_output": seen.get("llm_output"),        # a fingerprint and a preview of what came back
            "llm_request": attempt["llm_request"],       # the AnalyticsRequest the LLM filled in (None if unparseable)
            "validation": seen.get("validation"),        # issues found and coercions applied after the check
        })
    request = outcome.request
    prompt = res.system_prompt
    return {
        "language": {"detected": outcome.language, "locale": locale, "rule": LANGUAGE_RULE},
        "model": model,
        "llm_calls": outcome.llm_calls,
        "outcome": {"kind": outcome.kind, "message_key": outcome.message_key, "message_text": outcome.message_text,
                    "out_of_scope_reason": outcome.out_of_scope_reason},
        "attempts": attempts,
        "canonical_request": request.model_dump(mode="json") if request is not None else None,
        "defaults_applied": sorted({code for q in request.queries for code in q.defaults_applied}) if request else [],
        "system_prompt": {"chars": len(prompt), "sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                          "sections": _prompt_sections(prompt) if prompt else [],
                          "text": prompt if include_prompt else None},
    }


def _lookups(log: CallLog | None, directory_calls: int, client: Mapping[str, Any] | None) -> dict[str, Any]:
    http = log.snapshot()["http"] if log is not None else None
    return {"directory_calls": directory_calls, "client": dict(client) if client else None, "http": http}


def resolution_failed_section(log: CallLog | None, *, directory_calls: int,
                              client: Mapping[str, Any] | None) -> dict[str, Any]:
    """When the name look-ups themselves failed: only the calls that were made are known."""
    return {"status": "failed", "message_key": None, "message_params": {}, "field": None, "options": [],
            "scope": None, "entities": [], "queries": [], "lookups": _lookups(log, directory_calls, client)}


def resolution_section(outcome: ResolutionOutcome, log: CallLog | None, *, directory_calls: int,
                       client: Mapping[str, Any] | None) -> dict[str, Any]:
    request = outcome.request
    return {
        "status": outcome.status,
        "message_key": outcome.message_key,
        "message_params": dict(outcome.message_params),
        "field": outcome.field,
        "options": [option.model_dump(mode="json") for option in outcome.options],
        "scope": request.scope.model_dump(mode="json") if request is not None else None,
        "entities": [entity.model_dump(mode="json") for entity in request.entities] if request is not None else [],
        "queries": [query.model_dump(mode="json") for query in request.queries] if request is not None else [],
        "lookups": _lookups(log, directory_calls, client),
    }


def plan_section(plan: ExecutionPlan, preview: Sequence[str], *, elapsed_ms: int) -> dict[str, Any]:
    queries = []
    for query_plan in plan.queries:
        dump = query_plan.model_dump(mode="json")
        dump["strategy_label"] = STRATEGY_LABELS.get(query_plan.strategy, query_plan.strategy)
        for call in dump["calls"]:
            call["endpoint"] = ENDPOINTS.get(call["op"], call["op"])
        queries.append(dump)
    return {"queries": queries, "preview": list(preview), "elapsed_ms": elapsed_ms}


def execution_section(log: CallLog, *, client: Mapping[str, Any] | None, settings: Any, executor_ms: int,
                      logical_calls_made: int) -> dict[str, Any]:
    snapshot = log.snapshot()
    http = snapshot["http"]["summary"]
    return {
        "client": dict(client) if client else None,
        "limits": {key: getattr(settings, key, None) for key in (
            "tasks_time_budget_s", "tasks_max_rows", "tasks_max_enrich", "tasks_concurrency", "tasks_max_site_calls",
            "tasks_use_aggregates", "tasks_use_employee_stats")},
        "stats": {
            "logical_calls_made": logical_calls_made,
            "cache_hits": snapshot["cache_hits"],
            "http_requests": http["requests"], "http_retried": http["retried"], "http_errors": http["errors"],
            "executor_ms": executor_ms,
        },
        "calls": snapshot["calls"],
        "enrichment": snapshot["enrichment"],
        "http": snapshot["http"],
    }


def result_summary(result: ResultSet) -> dict[str, Any]:
    """The numbers of a ResultSet without its rows (they are in `data.results`)."""
    return {
        "interpretation": result.interpretation,
        "row_count_total": result.row_count_total,
        "group_count_total": result.group_count_total,
        "shown": {"rows": len(result.rows), "groups": len(result.groups), "subtasks": len(result.subtask_rows)},
        "totals": {m.name: m.value for m in result.totals},
        "yes_no": result.yes_no,
        "caveats": [caveat.model_dump(mode="json") for caveat in result.caveats],
        "definitions_used": list(result.definitions_used),
        "defaults_applied": list(result.defaults_applied),
        "data_as_of": result.data_as_of,
    }


def compute_section(records: Sequence[Mapping[str, Any]], results: Sequence[ResultSet]) -> dict[str, Any]:
    by_index = {result.query_index: result for result in results}
    queries = []
    for record in records:
        entry = dict(record)
        result = by_index.get(record["query_index"])
        if result is not None:
            entry.update(topic=result.topic, shape=result.shape, subject=result.subject, section=result.section,
                         result=result_summary(result))
        queries.append(entry)
    return {"queries": queries}


def answer_section(answer: AnswerResult, *, model: str | None, scope_text: str) -> dict[str, Any]:
    trace = answer.trace or {}
    return {
        "source": answer.source,
        "grounding": answer.grounding,
        "llm_calls": answer.llm_calls,
        "bad_numbers": list(answer.bad_numbers),
        "issues": list(getattr(answer, "issues", [])),   # missing_figures, yes_no_mismatch, empty_answer
        "model": model,
        "llm_configured": trace.get("llm_configured"),
        "final_text": answer.text,
        "follow_ups": list(answer.follow_ups),
        "scope_sentence": scope_text,
        "topic_guidance": trace.get("topic_guidance", []),
        "payload": trace.get("payload"),                 # exactly the (ID-free) data the LLM was given
        "system_prompt": trace.get("system_prompt"),
        "max_list_position_allowed": trace.get("max_ordinal"),
        "attempts": trace.get("attempts", []),
    }


def _own_error(exc: BaseException | None) -> bool:
    return exc is not None and type(exc).__name__.startswith(("TaskMgmt", "Execution"))


def error_section(exc: BaseException, *, node: str, step: str | None) -> dict[str, Any]:
    """Why the graph stopped with an error. For our own service errors the (short) message is shown, together with
    the underlying HTTP failure (status and path) when there is one; for anything else only the exception type and
    where it happened (file:line function), never its message."""
    frames = [f"{frame.filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{frame.lineno} {frame.name}"
              for frame in traceback.extract_tb(exc.__traceback__)[-4:]]
    cause = exc.__cause__
    return {
        "node": node,
        "step": step,
        "exception": type(exc).__name__,
        "kind": getattr(exc, "kind", None),
        "message": str(exc)[:200] if _own_error(exc) else None,
        "cause": ({"exception": type(cause).__name__, "status": getattr(cause, "status", None),
                   "path": getattr(cause, "path", None), "message": str(cause)[:200]}
                  if _own_error(cause) else None),
        "status": getattr(exc, "status", None),
        "path": getattr(exc, "path", None),
        "where": frames,
    }


def settings_section(settings: Any, *, models: Mapping[str, Any]) -> dict[str, Any]:
    source = settings.model_dump() if hasattr(settings, "model_dump") else dict(vars(settings))
    values = {key: value for key, value in sorted(source.items())
              if key.startswith(("tasks_", "taskmgmt_")) and not any(word in key for word in _SECRET_WORDS)}
    return {"models": dict(models), "values": values}


# --------------------------------------------------------------------------- assembly


def _audit_dicts(events: Sequence[Any]) -> list[dict[str, Any]]:
    out = []
    for event in events:
        out.append(event.model_dump(mode="json") if hasattr(event, "model_dump") else dict(event))
    return out


def _http_totals(data: Mapping[str, Any]) -> dict[str, int]:
    """HTTP attempts of the whole request: the name look-ups (resolve) plus the data calls (run)."""
    resolution_http = ((data.get("resolution") or {}).get("lookups") or {}).get("http")
    execution_http = (data.get("execution") or {}).get("http")
    summaries = [http["summary"] for http in (resolution_http, execution_http) if http]
    return {"requests": sum(s["requests"] for s in summaries), "retried": sum(s["retried"] for s in summaries),
            "errors": sum(s["errors"] for s in summaries), "total_ms": sum(s["total_ms"] for s in summaries)}


def _merge_routes(parts: Sequence[Mapping[str, Mapping[str, Any]]]) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for routes in parts:
        for route, stats in routes.items():
            into = merged.setdefault(route, {"requests": 0, "retried": 0, "errors": 0, "total_ms": 0, "max_ms": 0,
                                             "statuses": {}})
            for key in ("requests", "retried", "errors", "total_ms"):
                into[key] += stats[key]
            into["max_ms"] = max(into["max_ms"], stats["max_ms"])
            for code, count in stats["statuses"].items():
                into["statuses"][code] = into["statuses"].get(code, 0) + count
    return merged


def _api_calls(data: Mapping[str, Any]) -> dict[str, Any]:
    """The one place that answers "which backend API was called?": the name look-ups (resolve) and the data calls
    (execute) together, as readable lines. The full detail of each request stays in the two sections it comes from."""
    resolution = (data.get("resolution") or {}).get("lookups") or {}
    execution = data.get("execution") or {}
    stages = (("resolve", resolution.get("http")), ("execute", execution.get("http")))
    lines = [f"[{stage}] {line}" for stage, http in stages if http for line in http["lines"]]
    routes = _merge_routes([http["summary"]["by_route"] for _, http in stages if http])
    base_url = (execution.get("client") or {}).get("base_url") or (resolution.get("client") or {}).get("base_url")
    totals = _http_totals(data)
    return {
        "base_url": base_url,
        "requests": totals["requests"], "retried": totals["retried"], "errors": totals["errors"],
        "total_ms": totals["total_ms"],
        "lines": lines,
        "by_route": routes,
        "full_detail_in": ["resolution.lookups.http.requests", "execution.http.requests"],
    }


def _step_ms(data: Mapping[str, Any], step: str) -> int | None:
    timeline = {entry["node"]: entry["elapsed_ms"] for entry in data.get("timeline", [])}
    if step in ("understand", "resolve", "answer"):
        return timeline.get(STEPS[step][1])
    if step == "plan":
        return (data.get("plan") or {}).get("elapsed_ms")
    timings = [q.get("timings_ms") or {} for q in (data.get("compute") or {}).get("queries", [])]
    if step == "execute":
        return sum(t.get("fetch", 0) + t.get("enrich", 0) for t in timings) if timings else None
    return sum(t.get("compute", 0) for t in timings) if timings else None


def _summary(data: Mapping[str, Any], step: str) -> str | None:
    if step == "understand" and data.get("understanding"):
        u = data["understanding"]
        queries = len((u.get("canonical_request") or {}).get("queries", []))
        return f"{u['outcome']['kind']} · {queries} query(ies) · {u['llm_calls']} LLM call(s) · model {u['model']}"
    if step == "resolve" and data.get("resolution"):
        r = data["resolution"]
        http = (r["lookups"].get("http") or {}).get("summary", {}).get("requests", 0)
        return f"{r['status']} · {len(r['entities'])} entity(ies) · {http} look-up request(s)"
    if step == "plan" and data.get("plan"):
        plan = data["plan"]
        calls = sum(len(q["calls"]) for q in plan["queries"])
        return " + ".join(f"Q{q['query_index']} {q['strategy']} {q['strategy_label']}" for q in plan["queries"]) + \
            f" · {calls} planned call(s)"
    if step == "execute" and data.get("execution"):
        s = data["execution"]["stats"]
        return f"{s['logical_calls_made']} call(s) · {s['http_requests']} HTTP request(s) · {s['cache_hits']} cache hit(s)"
    if step == "compute" and data.get("compute"):
        rows = [q["result"]["row_count_total"] for q in data["compute"]["queries"] if q.get("result")]
        return f"{len(rows)} result(s) · matching rows {rows}"
    if step == "answer" and data.get("answer"):
        a = data["answer"]
        return f"{a['source']} · grounding {a['grounding']} · {a['llm_calls']} LLM call(s)"
    return None


def _pipeline(data: Mapping[str, Any], *, kind: str, finished_in: str) -> list[dict[str, Any]]:
    error = data.get("error") or {}
    stop: str | None = None
    if kind != "analytics":
        if error.get("step") in STEPS:
            stop = error["step"]
        else:  # the first step of the node that ended the graph
            stop = next((step for step, (_, node, _) in STEPS.items() if node == finished_in), None)
    entries: list[dict[str, Any]] = []
    stopped = False
    for step, (part, node, section) in STEPS.items():
        entry: dict[str, Any] = {"step": step, "part": part, "node": node}
        if stopped:
            entry["status"] = "not_reached"
        elif step == stop:
            entry["status"] = "error" if kind == "error" else "stopped"
            stopped = True
        else:
            entry["status"] = "ok" if data.get(section) is not None else "skipped"
        entry["elapsed_ms"] = _step_ms(data, step) if entry["status"] != "not_reached" else None
        entry["summary"] = _summary(data, step) if entry["status"] != "not_reached" else None
        entries.append(entry)
    return entries


def _refusal(bad_numbers: Any, issues: Any) -> str:
    """Why an answer was refused, in a few words."""
    reasons = []
    if bad_numbers:
        reasons.append(f"numbers not in the data: {list(bad_numbers)}")
    if issues:
        reasons.append(f"problems: {list(issues)}")
    return "; ".join(reasons) or "its answer could not be read"


def _warnings(data: Mapping[str, Any]) -> list[str]:
    warnings: list[str] = []
    understanding = data.get("understanding") or {}
    if understanding.get("llm_calls", 0) > 1:
        warnings.append(f"understanding needed {understanding['llm_calls']} LLM calls")
    if any((a.get("validation") or {}).get("issues") for a in understanding.get("attempts", [])):
        warnings.append("the LLM's request had validation issues (see understanding.attempts)")
    http = _http_totals(data)
    if http["retried"]:
        warnings.append(f"{http['retried']} HTTP attempt(s) failed and were retried")
    if http["errors"]:
        warnings.append(f"{http['errors']} HTTP attempt(s) ended with an error status")
    answer = data.get("answer") or {}
    if answer.get("grounding") == "fallback":
        warnings.append(f"the answer fell back to the template ({_refusal(answer.get('bad_numbers'), answer.get('issues'))})")
    elif answer.get("grounding") == "retry_pass":
        first = (answer.get("attempts") or [{}])[0]
        warnings.append(f"the first answer was refused and rewritten ({_refusal(first.get('bad_numbers'), first.get('issues'))})")
    elif answer.get("grounding") == "skipped":
        warnings.append("the answering LLM is not configured: the template answered")
    codes = sorted({c["code"] for q in (data.get("compute") or {}).get("queries", [])
                    for c in ((q.get("result") or {}).get("caveats") or [])})
    if codes:
        warnings.append("caveats: " + ", ".join(codes))
    return warnings


def assemble(data: Mapping[str, Any], *, question: str, kind: str, reason: str | None, language: str,
             finished_in: str, audit: Sequence[Any], settings: Any, models: Mapping[str, Any]) -> dict[str, Any]:
    timeline = data.get("timeline", [])
    computes = (data.get("compute") or {}).get("queries", [])
    execution_stats = (data.get("execution") or {}).get("stats") or {}
    plan_queries = (data.get("plan") or {}).get("queries", [])
    canonical = (data.get("understanding") or {}).get("canonical_request") or {}
    out: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "overview": {
            "question": question,
            "language": language,
            "kind": kind,
            "ok": kind != "error",
            "reason": reason,
            "finished_in": finished_in,
            "total_ms": sum(entry["elapsed_ms"] for entry in timeline),
            "llm_calls": {"understand": (data.get("understanding") or {}).get("llm_calls", 0),
                          "answer": (data.get("answer") or {}).get("llm_calls", 0)},
            "http": _http_totals(data),
            "logical_calls": {"made": execution_stats.get("logical_calls_made", 0),
                              "cache_hits": execution_stats.get("cache_hits", 0)},
            "queries": len(plan_queries) or len(canonical.get("queries", [])),
            "strategies": [q["strategy"] for q in plan_queries],
            "results": [{"query": q["query_index"], "strategy": q["strategy"], "shape": q.get("shape"),
                         "interpretation": q["result"]["interpretation"], "totals": q["result"]["totals"],
                         "matching_rows": q["result"]["row_count_total"], "groups": q["result"]["group_count_total"]}
                        for q in computes if q.get("result")],
            "warnings": _warnings(data),
        },
        "pipeline": _pipeline(data, kind=kind, finished_in=finished_in),
        "api_calls": _api_calls(data),
        "timeline": list(timeline),
    }
    for section in ("request", "understanding", "resolution", "plan", "execution", "compute", "answer", "error"):
        if data.get(section) is not None:
            out[section] = data[section]
    out["settings"] = settings_section(settings, models=models)
    out["audit"] = _audit_dicts(audit)
    return out
