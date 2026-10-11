"""Debug tracing helpers: a thread-safe log of what one stage did against the Task Management service.

A `CallLog` is created per request and per stage (resolve, run) only when `TASKS_ANALYZER_DEBUG` is on. It collects:
- `http`: every HTTP attempt the client made (fed by `TaskMgmtClient.observe`), retries included;
- `calls`: every logical call the executor asked for, including cache hits, each pointing at its HTTP attempts;
- `enrichment`: what the activity / details look-ups did.
Nothing here ever holds a token or a response body.
"""
from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator
from urllib.parse import urlencode

from app.integrations.taskmgmt.client import CountsResult, RowsResult
from app.modules.tasks_analyzer.models.plan import ApiCall

MAX_HTTP_LISTED = 200         # attempts listed one by one; the summary always counts all of them
MAX_COUNT_ITEMS = 40          # groups of an aggregate call shown in a call summary
MAX_HTTP_LINES = 100          # readable lines (per-task look-ups are collapsed into one line, so this is rarely reached)


def summarize_result(result: Any) -> dict[str, Any]:
    """A few numbers about what a client call returned (never the rows themselves)."""
    if isinstance(result, RowsResult):
        return {"rows": len(result.rows), "total": result.total, "incomplete": result.incomplete,
                "duplicates": result.duplicates, "http_requests": result.requests_made}
    if isinstance(result, CountsResult):
        pairs = [[item.label, item.count] for item in result.items]
        summary: dict[str, Any] = {"groups": len(pairs), "total": result.total, "counts": pairs[:MAX_COUNT_ITEMS]}
        if len(pairs) > MAX_COUNT_ITEMS:
            summary["more_groups"] = len(pairs) - MAX_COUNT_ITEMS
        return summary
    if isinstance(result, list):
        return {"events": len(result)}
    subtasks = getattr(result, "subtasks", None)
    if subtasks is not None:
        return {"status": getattr(result, "status", None), "subtasks": len(subtasks)}
    return {}


def summarize_http(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Totals over the HTTP attempts, overall and per route."""
    by_route: dict[str, dict[str, Any]] = {}
    for entry in entries:
        route = by_route.setdefault(f"{entry['method']} {entry['path']}", {
            "requests": 0, "retried": 0, "errors": 0, "total_ms": 0, "max_ms": 0, "statuses": {}})
        route["requests"] += 1
        route["retried"] += 1 if entry.get("will_retry") else 0
        route["errors"] += 1 if entry.get("status") is None or entry["status"] >= 400 else 0
        route["total_ms"] += entry.get("elapsed_ms") or 0
        route["max_ms"] = max(route["max_ms"], entry.get("elapsed_ms") or 0)
        key = str(entry.get("status")) if entry.get("status") is not None else "no_response"
        route["statuses"][key] = route["statuses"].get(key, 0) + 1
    return {
        "requests": len(entries),
        "retried": sum(route["retried"] for route in by_route.values()),
        "errors": sum(route["errors"] for route in by_route.values()),
        "total_ms": sum(route["total_ms"] for route in by_route.values()),
        "by_route": by_route,
    }


def _line(entry: dict[str, Any]) -> str:
    """One readable line for one HTTP attempt: `#3 POST /path?query {body} → 200 · 269 rows · 12 ms`."""
    query = f"?{urlencode(entry['params'])}" if entry.get("params") else ""
    head = f"#{entry['n']} {entry['method']} {entry['path']}{query}"
    if entry.get("body"):
        head += " " + json.dumps(entry["body"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    response = entry.get("response") or {}
    tail = f"→ {entry['status'] if entry.get('status') is not None else 'no response'}"
    if "rows" in response:
        tail += f" · {response['rows']} rows"
    tail += f" · {entry.get('elapsed_ms', 0)} ms"
    if entry.get("attempt", 1) > 1 or entry.get("will_retry"):
        tail += f" · attempt {entry.get('attempt', 1)}/{entry.get('max_attempts', '?')}" + (
            ", retrying" if entry.get("will_retry") else "")
    if entry.get("error"):
        tail += f" · {entry['error']}"
    return f"{head} {tail}"


def _http_lines(entries: list[dict[str, Any]], grouped: set[int]) -> list[str]:
    """Readable lines for all attempts. Attempts in `grouped` (the per-task look-ups) become ONE line per route,
    placed where the route first appeared."""
    lines: list[str | None] = []
    slot: dict[tuple[str, str], int] = {}
    members: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in entries:
        if entry["n"] not in grouped:
            lines.append(_line(entry))
            continue
        key = (entry["method"], entry["path"])
        if key not in members:
            members[key], slot[key] = [], len(lines)
            lines.append(None)
        members[key].append(entry)
    for (method, path), group in members.items():
        statuses: dict[str, int] = {}
        for member in group:
            code = str(member["status"]) if member.get("status") is not None else "no response"
            statuses[code] = statuses.get(code, 0) + 1
        lines[slot[(method, path)]] = (
            f"#{group[0]['n']}-#{group[-1]['n']} {method} {path}?id=<task id> ×{len(group)} → "
            + ", ".join(f"{code} ×{count}" for code, count in statuses.items())
            + f" · {sum(m.get('elapsed_ms', 0) for m in group)} ms in total")
    text = [line for line in lines if line is not None]
    if len(text) > MAX_HTTP_LINES:
        text = [*text[:MAX_HTTP_LINES], f"… {len(text) - MAX_HTTP_LINES} more (see requests)"]
    return text


def _what(call: ApiCall) -> dict[str, Any]:
    """What a call was about: its filter body and/or the task id (only the parts that exist)."""
    out: dict[str, Any] = {}
    if call.filter:
        out["filter"] = dict(call.filter)
    if call.task_id is not None:
        out["task_id"] = call.task_id
    return out


def _group_enrichment(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per enrichment operation instead of one per task (there can be 150): how many calls, how many came
    from the cache, how many failed (with the task ids), and the HTTP attempts they made."""
    plain = [call for call in calls if call["tag"] != "enrich"]
    grouped: list[dict[str, Any]] = []
    for op in dict.fromkeys(call["op"] for call in calls if call["tag"] == "enrich"):
        members = [call for call in calls if call["tag"] == "enrich" and call["op"] == op]
        misses = [call for call in members if call["cache"] == "miss"]
        failures = [{"task_id": call["task_id"], "error": call.get("error")} for call in misses
                    if call.get("outcome") == "error"]
        grouped.append({
            "seq": members[0]["seq"], "seq_last": members[-1]["seq"], "op": op, "tag": "enrich", "count": len(members),
            "cache_hits": len(members) - len(misses), "ok": len(misses) - len(failures), "failed": len(failures),
            "failures": failures[:20], "elapsed_ms": sum(call.get("elapsed_ms", 0) for call in misses),
            "http": [n for call in members for n in call["http"]],
        })
    return sorted([*plain, *grouped], key=lambda call: call["seq"])


class CallLog:
    """Thread-safe: the executor runs its calls on a thread pool."""

    def __init__(self, stage: str) -> None:
        self.stage = stage
        self._lock = threading.Lock()
        self._local = threading.local()
        self._http: list[dict[str, Any]] = []
        self._calls: list[dict[str, Any]] = []
        self._enrichment: list[dict[str, Any]] = []

    # ---- HTTP attempts (TaskMgmtClient.observe callback)

    def on_http(self, entry: dict[str, Any]) -> None:
        call = getattr(self._local, "call", None)      # the logical call this attempt belongs to
        with self._lock:
            self._http.append({"n": len(self._http) + 1, "call": call, **entry})

    # ---- logical calls (Executor)

    def begin(self, call: ApiCall) -> dict[str, Any]:
        """Registers a call that is about to run; the executor fills in the outcome with `finish`."""
        with self._lock:
            record: dict[str, Any] = {"seq": len(self._calls) + 1, "op": call.op, "tag": call.tag, "cache": "miss",
                                      **_what(call)}
            self._calls.append(record)
        return record

    def hit(self, call: ApiCall) -> None:
        """A call that was already made (or is being made) for this request: nothing was sent."""
        with self._lock:
            self._calls.append({"seq": len(self._calls) + 1, "op": call.op, "tag": call.tag, "cache": "hit",
                                **_what(call)})

    @contextmanager
    def running(self, record: dict[str, Any]) -> Iterator[None]:
        """HTTP attempts made inside this block are attributed to `record`. Also times the call."""
        self._local.call = record["seq"]
        started = time.perf_counter()
        try:
            yield
        finally:
            record["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
            self._local.call = None

    def enrichment(self, record: dict[str, Any]) -> None:
        with self._lock:
            self._enrichment.append(record)

    # ---- read

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            http = [dict(entry) for entry in self._http]
            calls = [dict(call) for call in self._calls]
            enrichment = list(self._enrichment)
        for call in calls:   # which HTTP attempts each call made
            call["http"] = [entry["n"] for entry in http if entry["call"] == call["seq"]]
        listed = [{k: v for k, v in entry.items() if k != "url"} for entry in http[:MAX_HTTP_LISTED]]
        enriching = {n for call in calls if call["tag"] == "enrich" for n in call["http"]}
        return {
            "cache_hits": sum(1 for call in calls if call["cache"] == "hit"),
            "calls": _group_enrichment(calls),
            "enrichment": enrichment,
            "http": {"summary": summarize_http(http), "lines": _http_lines(http, enriching), "requests": listed,
                     "omitted": max(0, len(http) - MAX_HTTP_LISTED)},
        }
