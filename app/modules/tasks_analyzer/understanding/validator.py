"""Deterministic clean-up (coercions) and checks (validation issues) of the LLM's AnalyticsRequest.

Coercions never fail and are recorded as notes. What the checks still find are the issues: all of them are
repairable (one repair call) except `detail_needs_target`.
"""
from __future__ import annotations

import math
import re
from datetime import date

from app.modules.tasks_analyzer.models.request import (
    AnalyticsQuery,
    AnalyticsRequest,
    UnderstandContext,
    ValidationIssue,
)
from app.modules.tasks_analyzer.semantic.catalog import FIELDS, LIST_SORT_FIELDS, lookup_enum_synonym
from app.modules.tasks_analyzer.understanding.preprocess import ARABIC_DIGITS

# Which part of the vocabulary a subtask query may use.
SUBTASK_FIELDS = frozenset({"subtask_status", "is_overdue", "days_overdue", "assignee", "title", "site", "priority"})
SUBTASK_METRICS = frozenset({"task_count", "share_pct", "overdue_count"})
SUBTASK_DIMENSIONS = frozenset({"subtask_status", "parent_task", "assignee"})
SUBTASK_ONLY_DIMENSIONS = frozenset({"subtask_status", "parent_task"})

_ENUM_KIND = {
    "status": "status", "status_category": "category", "priority": "priority",
    "subtask_status": "subtask_status", "assignment_type": "assignment_type",
}
_ME_WORDS = frozenset({"@me", "me", "i", "myself", "أنا", "انا"})
_NUMBER_WORDS = re.compile(r"%|days?|أيام|يوم", re.IGNORECASE)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _normalize_number(value: str) -> str:
    """'٣ أيام' → '3', '50%' → '50', '2.50' → '2.5'. A value that still isn't a number is returned unchanged."""
    cleaned = _NUMBER_WORDS.sub("", value.translate(ARABIC_DIGITS)).strip()
    try:
        number = float(cleaned)
    except ValueError:
        return value
    if not math.isfinite(number):
        return value
    return str(int(number)) if number.is_integer() else str(number)


def _is_number(value: str) -> bool:
    try:
        return math.isfinite(float(value))
    except ValueError:
        return False


def _coerce_query(q: AnalyticsQuery, path: str, notes: list[str]) -> None:
    if q.shape == "summary" and (q.metrics or q.group_by or q.sort is not None or q.limit is not None):
        q.metrics, q.group_by, q.sort, q.limit = [], [], None, None
        notes.append(f"{path}: summary cleared metrics/group_by/sort/limit")

    if q.limit is not None and not 1 <= q.limit <= 50:
        notes.append(f"{path}.limit: {q.limit} -> {_clamp(q.limit, 1, 50)}")
        q.limit = _clamp(q.limit, 1, 50)
    if q.stale_after_days is not None and not 1 <= q.stale_after_days <= 365:
        notes.append(f"{path}.stale_after_days: {q.stale_after_days} -> {_clamp(q.stale_after_days, 1, 365)}")
        q.stale_after_days = _clamp(q.stale_after_days, 1, 365)
    tw = q.time_window
    if tw is not None and tw.n_days is not None and not 1 <= tw.n_days <= 365:
        notes.append(f"{path}.time_window.n_days: {tw.n_days} -> {_clamp(tw.n_days, 1, 365)}")
        tw.n_days = _clamp(tw.n_days, 1, 365)

    seen: set[tuple] = set()
    kept = []
    for fi, f in enumerate(q.filters):
        fpath = f"{path}.filters[{fi}]"
        spec = FIELDS[f.field]
        if f.op in ("is_true", "is_false") and f.values:
            notes.append(f"{fpath}.values: dropped for {f.op}")
            f.values = []
        for vi, value in enumerate(f.values):
            new = value
            if spec.type == "enum":
                code = lookup_enum_synonym(_ENUM_KIND[f.field], value)
                if code is not None:
                    new = code
            elif spec.type == "number":
                new = _normalize_number(value)
            elif spec.allows_me and value.strip().casefold() in _ME_WORDS:
                new = "@me"
            if new != value:
                notes.append(f"{fpath}.values[{vi}]: {value!r} -> {new!r}")
                f.values[vi] = new
        key = (f.field, f.op, tuple(f.values))
        if key in seen:
            notes.append(f"{fpath}: duplicate removed")
            continue
        seen.add(key)
        kept.append(f)
    q.filters = kept


def _issue(issues: list[ValidationIssue], code: str, path: str, message: str, repairable: bool = True) -> None:
    issues.append(ValidationIssue(code=code, path=path, message=message, repairable=repairable))


def _valid_date(value: str) -> bool:
    if not _ISO_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _check_query(q: AnalyticsQuery, path: str, issues: list[ValidationIssue]) -> None:
    for fi, f in enumerate(q.filters):
        fpath = f"{path}.filters[{fi}]"
        spec = FIELDS[f.field]
        if q.subject == "subtask" and f.field not in SUBTASK_FIELDS:
            _issue(issues, "subject_field_mismatch", f"{fpath}.field",
                   f"field '{f.field}' can't be used with subject 'subtask'; allowed: {', '.join(sorted(SUBTASK_FIELDS))}")
        if q.subject == "task" and f.field == "subtask_status":
            _issue(issues, "subject_field_mismatch", f"{fpath}.field",
                   "field 'subtask_status' needs subject 'subtask'")
        if f.op not in spec.ops:
            _issue(issues, "op_not_allowed_for_field", f"{fpath}.op",
                   f"op '{f.op}' is not allowed for field '{f.field}'; allowed: {', '.join(spec.ops)}")
        count = len(f.values)
        if f.op in ("in", "not_in"):
            wrong, need = count < 1, "at least 1 value"
        elif f.op in ("contains", "gt", "gte", "lt", "lte", "eq"):
            wrong, need = count != 1, "exactly 1 value"
        elif f.op == "between":
            wrong, need = count != 2, "exactly 2 values"
        else:
            wrong, need = False, ""
        if wrong:
            _issue(issues, "values_count", f"{fpath}.values", f"op '{f.op}' needs {need}, got {count}")
        if spec.type == "enum":
            for vi, value in enumerate(f.values):
                if value not in spec.values:
                    _issue(issues, "unknown_value", f"{fpath}.values[{vi}]",
                           f"'{value}' is not a valid value of '{f.field}'; allowed: {', '.join(spec.values)}")
        if spec.type == "number":
            for vi, value in enumerate(f.values):
                if not _is_number(value):
                    _issue(issues, "not_a_number", f"{fpath}.values[{vi}]",
                           f"'{value}' is not a number (field '{f.field}')")
        if "@me" in f.values and not spec.allows_me:
            _issue(issues, "at_me_not_allowed", f"{fpath}.values",
                   f"'@me' is only allowed for: {', '.join(n for n, s in FIELDS.items() if s.allows_me)}")

    if q.subject == "subtask":
        for mi, metric in enumerate(q.metrics):
            if metric not in SUBTASK_METRICS:
                _issue(issues, "subject_metric_mismatch", f"{path}.metrics[{mi}]",
                       f"metric '{metric}' can't be used with subject 'subtask'; allowed: {', '.join(sorted(SUBTASK_METRICS))}")
    for di, dim in enumerate(q.group_by):
        if q.subject == "subtask" and dim not in SUBTASK_DIMENSIONS:
            _issue(issues, "subject_dimension_mismatch", f"{path}.group_by[{di}]",
                   f"dimension '{dim}' can't be used with subject 'subtask'; allowed: {', '.join(sorted(SUBTASK_DIMENSIONS))}")
        if q.subject == "task" and dim in SUBTASK_ONLY_DIMENSIONS:
            _issue(issues, "subject_dimension_mismatch", f"{path}.group_by[{di}]",
                   f"dimension '{dim}' needs subject 'subtask'")
    if len(q.group_by) > 2:
        _issue(issues, "group_by_too_many", f"{path}.group_by", f"at most 2 dimensions, got {len(q.group_by)}")
    if len(set(q.group_by)) != len(q.group_by):
        _issue(issues, "group_by_duplicate", f"{path}.group_by", "a dimension is repeated")

    tw = q.time_window
    if tw is not None:
        if tw.preset in ("last_n_days", "next_n_days") and tw.n_days is None:
            _issue(issues, "time_window_incomplete", f"{path}.time_window.n_days", f"preset '{tw.preset}' needs n_days")
        if tw.preset == "custom" and not tw.from_date and not tw.to_date:
            _issue(issues, "time_window_incomplete", f"{path}.time_window",
                   "preset 'custom' needs from_date and/or to_date")
        for name in ("from_date", "to_date"):
            value = getattr(tw, name)
            if value is not None and not _valid_date(value):
                _issue(issues, "bad_date", f"{path}.time_window.{name}", f"'{value}' is not a YYYY-MM-DD date")

    if q.sort is not None:
        if q.shape in ("metric", "breakdown") and q.sort.by not in set(q.metrics) | {"task_count"}:
            _issue(issues, "sort_by_unknown", f"{path}.sort.by",
                   f"'{q.sort.by}' must be one of this query's metrics (or task_count)")
        if q.shape == "list" and q.sort.by not in LIST_SORT_FIELDS:
            _issue(issues, "sort_by_unknown", f"{path}.sort.by",
                   f"'{q.sort.by}' must be one of: {', '.join(LIST_SORT_FIELDS)}")

    if q.shape == "detail" and not (q.target_task and q.target_task.strip()):
        _issue(issues, "detail_needs_target", f"{path}.target_task",
               "a detail question needs the task name", repairable=False)


def coerce_and_validate(req: AnalyticsRequest, ctx: UnderstandContext) -> tuple[AnalyticsRequest, list[ValidationIssue], list[str]]:
    """Returns (coerced request, issues, coercion notes). Coercions never fail; issues are what remains."""
    coerced = req.model_copy(deep=True)
    notes: list[str] = []
    if not 0.0 <= coerced.confidence <= 1.0:
        notes.append(f"confidence: {coerced.confidence} -> {min(1.0, max(0.0, coerced.confidence))}")
        coerced.confidence = min(1.0, max(0.0, coerced.confidence))
    for qi, query in enumerate(coerced.queries):
        _coerce_query(query, f"queries[{qi}]", notes)

    issues: list[ValidationIssue] = []
    if not (coerced.out_of_scope or coerced.needs_clarification) and not 1 <= len(coerced.queries) <= 3:
        _issue(issues, "queries_count", "queries", f"an analytics request needs 1 to 3 queries, got {len(coerced.queries)}")
    for qi, query in enumerate(coerced.queries):
        _check_query(query, f"queries[{qi}]", issues)
    return coerced, issues, notes
