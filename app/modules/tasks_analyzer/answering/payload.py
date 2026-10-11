"""ResultSet → the trimmed, ID-free JSON the answering LLM sees. IDs never leave this module (D-21)."""
from __future__ import annotations

import json
import re
from typing import Any, Sequence

from app.core.i18n import has_key, t
from app.modules.tasks_analyzer.answering.formatting import short_date
from app.modules.tasks_analyzer.models.result import (
    DetailResult,
    GroupResult,
    MetricValue,
    ResultSet,
    RowResult,
    SubtaskRow,
)

MAX_ITEMS = 10
_TIMED = re.compile(r"\b(today|tomorrow)\b|اليوم|غدًا|غدا", re.IGNORECASE)


def current_year(results: Sequence[ResultSet]) -> int | None:
    """The year of the data (from `data_as_of`), so a date in another year can show its year."""
    for result in results:
        if result.data_as_of[:4].isdigit():
            return int(result.data_as_of[:4])
    return None


def wants_time(result: ResultSet) -> bool:
    """Times are shown only for a 'today' / 'tomorrow' window (found in the sentence that describes the result)."""
    return bool(_TIMED.search(result.interpretation))


def _drop_none(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}


def _metrics(metrics: Sequence[MetricValue]) -> dict[str, float]:
    return {m.name: m.value for m in metrics if m.value is not None}


def _row(row: RowResult, lang: str, year: int | None, timed: bool) -> dict[str, Any]:
    return _drop_none({
        "title": row.title, "status": row.status_label, "priority": row.priority_label,
        "due": short_date(row.due_at, lang, current_year=year, with_time=timed) or None,
        "days_overdue": row.days_overdue, "due_in_days": row.due_in_days, "idle_days": row.idle_days,
        "days_in_status": row.days_in_status, "stale_reason": row.stale_reason, "progress_pct": row.progress_pct,
        "site": row.site_name, "assignees": row.assignees or None, "lead": row.lead_name,
        "completed": short_date(row.completed_at, lang, current_year=year, with_time=timed) or None,
        "completed_late": row.completed_late,
    })


def _subtask(row: SubtaskRow, lang: str, year: int | None, timed: bool) -> dict[str, Any]:
    return _drop_none({
        "title": row.title, "status": row.status_label,
        "due": short_date(row.due_at, lang, current_year=year, with_time=timed) or None,
        "assignee": row.assignee, "days_overdue": row.days_overdue, "parent": row.parent_title,
    })


def _group(group: GroupResult) -> dict[str, Any]:
    return {"label": " / ".join(group.label.values()), "metrics": _metrics(group.metrics)}


def _detail(detail: DetailResult, lang: str, year: int | None, timed: bool) -> dict[str, Any]:
    return _drop_none({
        "task": _row(detail.task, lang, year, timed),
        "subtasks": [_subtask(s, lang, year, timed) for s in detail.subtasks[:MAX_ITEMS]],
        "subtasks_done": detail.subtasks_done, "subtasks_total": detail.subtasks_total,
        "checklist_done": detail.checklist_done, "checklist_total": detail.checklist_total,
        "last_activity": short_date(detail.last_activity_at, lang, current_year=year, with_time=timed) or None,
        "status_since": short_date(detail.status_since, lang, current_year=year, with_time=timed) or None,
        "activity_count": detail.activity_count,
    })


def _result(result: ResultSet, lang: str, year: int | None) -> dict[str, Any]:
    """Only the fields that mean something for the shape. Empty lists and zero counts that don't apply (e.g. `rows: []`
    on a count question) are NOT sent: a model read them as "nothing matched" and answered "no tasks" next to a total
    of 34. An empty result says so explicitly with `nothing_matched`; a "how many more" is given, never computed."""
    timed = wants_time(result)
    out: dict[str, Any] = {"section": result.section, "shape": result.shape, "interpretation": result.interpretation,
                           "totals": _metrics(result.totals) or None, "yes_no": result.yes_no}
    if result.shape == "breakdown":
        groups = [_group(g) for g in result.groups[:MAX_ITEMS]]
        if groups:
            out.update(groups=groups, group_count_total=result.group_count_total)
            if result.group_count_total > len(groups):
                out["more_groups"] = result.group_count_total - len(groups)
        else:
            out["nothing_matched"] = True
    elif result.shape == "list":
        if result.subject == "subtask":
            key, items = "subtasks", [_subtask(s, lang, year, timed) for s in result.subtask_rows[:MAX_ITEMS]]
        else:
            key, items = "rows", [_row(r, lang, year, timed) for r in result.rows[:MAX_ITEMS]]
        if items:
            out.update({key: items, "row_count_total": result.row_count_total})
            if result.row_count_total > len(items):
                out["more_rows"] = result.row_count_total - len(items)
        else:
            out["nothing_matched"] = True
    elif result.shape == "detail" and result.detail is not None:
        out["detail"] = _detail(result.detail, lang, year, timed)
    return _drop_none(out)


def assumption_params(result: ResultSet, code: str, lang: str) -> dict[str, Any] | None:
    """Parameters of an assumption sentence, or None when the sentence doesn't apply to this result."""
    if code == "default_group_by":
        if not result.groups:
            return None
        return {"dimension": t(f"ta.dim.{next(iter(result.groups[0].key))}", lang=lang)}
    if code == "default_limit":
        rows = min(MAX_ITEMS, len(result.rows) or len(result.subtask_rows))   # what the answer actually shows
        groups = min(MAX_ITEMS, len(result.groups))
        if rows and result.row_count_total > rows:
            return {"limit": rows}
        if groups and result.group_count_total > groups:
            return {"limit": groups}
        return None
    return {}


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def build_payload(*, question: str, language: str, scope_sentence: str, results: Sequence[ResultSet]) -> dict:
    year = current_year(results)
    assumptions: list[str] = []
    caveats: list[str] = []
    definitions: list[str] = []
    for result in results:
        for code in result.defaults_applied:
            key = f"ta.assume.{code}"
            params = assumption_params(result, code, language) if has_key(key) else None
            if params is not None:
                assumptions.append(t(key, lang=language, **params))
        for caveat in result.caveats:
            key = f"ta.caveat.{caveat.code}"
            if has_key(key):
                caveats.append(t(key, lang=language, **caveat.params))
        for code in result.definitions_used:
            match = re.fullmatch(r"stale_(\d+)d", code)
            if match:
                definitions.append(t("ta.def.stale", lang=language, days=match.group(1)))
            elif has_key(f"ta.def.{code}"):
                definitions.append(t(f"ta.def.{code}", lang=language))
    return {
        "question": question, "language": language, "scope": scope_sentence,
        "results": [_result(r, language, year) for r in results],
        "assumptions": _unique(assumptions), "caveats": _unique(caveats), "definitions": _unique(definitions),
    }


def payload_text(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)
