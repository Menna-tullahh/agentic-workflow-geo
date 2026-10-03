"""A short, readable text form of an execution plan (for the audit log and TASKS_ANALYZER_DEBUG)."""
from __future__ import annotations

import json
from typing import Any

from app.modules.tasks_analyzer.models.plan import ApiCall, ExecutionPlan, QueryPlan

_ENDPOINTS = {
    "cards": "POST board/cards",
    "counts_status": "POST board/by-status",
    "counts_priority": "POST board/by-priority",
    "counts_site": "POST board/by-site",
    "counts_employee": "POST board/by-employee",
    "task_list": "GET tasks",
    "details": "GET tasks/details",
    "activity_log": "GET tasks/activity-log",
}
_STRATEGY_LABELS = {
    "R1": "detail", "R2": "subtasks", "R3a": "totals", "R3b": "grouped counts", "R4": "caller stats", "R5": "rows",
}
_ID_KEYS = ("siteIds", "assigneeEmployeeId", "id")


def _short(value: str) -> str:
    return value if len(value) <= 4 else value[:4] + "…"


def _shorten_ids(body: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in body.items():
        if key in _ID_KEYS and isinstance(value, list):
            out[key] = [_short(str(v)) for v in value]
        elif key in _ID_KEYS and isinstance(value, str):
            out[key] = _short(value)
        else:
            out[key] = value
    return out


def _call_line(call: ApiCall) -> str:
    body = dict(call.filter)
    if call.task_id is not None:
        body["id"] = call.task_id
    text = json.dumps(_shorten_ids(body), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"  {_ENDPOINTS[call.op]} {text}  [{call.tag}]"


def _query_lines(qp: QueryPlan) -> list[str]:
    summary = f"Q{qp.query_index} {qp.strategy} {_STRATEGY_LABELS[qp.strategy]} · site_tagging={qp.site_tagging}"
    if qp.enrichment is not None:
        summary += f" · enrich={qp.enrichment.kind}[{','.join(qp.enrichment.reasons)}] max {qp.enrichment.max_tasks}"
    lines = [summary, *(_call_line(call) for call in qp.calls)]
    if qp.residual_fields:
        lines.append(f"  client: {', '.join(qp.residual_fields)}")
    return lines


def plan_preview(plan: ExecutionPlan) -> list[str]:
    """One readable line per call plus one summary line per query (and a `client:` line when something is filtered
    client-side). Long ids are shortened to their first 4 characters plus `…`."""
    return [line for qp in plan.queries for line in _query_lines(qp)]
