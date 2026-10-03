"""Deterministic, plain-text answers (the fallback when the LLM is off or not grounded) and message rendering."""
from __future__ import annotations

from typing import Any, Sequence

from app.core.i18n import has_key, t
from app.modules.tasks_analyzer.answering.formatting import fmt_number, is_arabic, short_date
from app.modules.tasks_analyzer.answering.payload import (
    MAX_ITEMS,
    assumption_params,
    current_year,
    wants_time,
)
from app.modules.tasks_analyzer.models.result import DetailResult, MetricValue, ResultSet, RowResult, SubtaskRow
from app.modules.tasks_analyzer.resolution.messages import format_options


def _join(lang: str, parts: list[str]) -> str:
    return ("، " if is_arabic(lang) else ", ").join(parts)


def _trim_period(text: str) -> str:
    return text.rstrip().rstrip(".")


def _metric_line(metric: MetricValue, lang: str) -> str:
    value = fmt_number(metric.value, metric.unit)
    if metric.value is not None:
        if metric.unit == "pct":
            value += "%"
        elif metric.unit == "days":
            value += f" {t('ta.tpl.days', lang=lang)}"
    return f"{t(f'ta.metric.{metric.name}', lang=lang)}: {value}"


def _metric_value(metrics: Sequence[MetricValue], name: str) -> float | None:
    for metric in metrics:
        if metric.name == name:
            return metric.value
    return None


def _more(lang: str, total: int, shown: int) -> list[str]:
    return [t("ta.tpl.and_more", lang=lang, n=total - shown)] if total > shown else []


def _render_metric(result: ResultSet, lang: str) -> list[str]:
    if result.yes_no is not None:
        count = _metric_value(result.totals, "task_count")
        head = t("ta.tpl.yes" if result.yes_no else "ta.tpl.no", lang=lang)
        line = f"{_trim_period(result.interpretation)}: {fmt_number(count, 'count')}" if count is not None else None
        return [head] + ([line] if line else [])
    return [_metric_line(m, lang) for m in result.totals]


def _render_breakdown(result: ResultSet, lang: str) -> list[str]:
    dimension = t(f"ta.dim.{next(iter(result.groups[0].key))}", lang=lang)
    lines = [t("ta.tpl.breakdown_header", lang=lang, interpretation=_trim_period(result.interpretation),
               dimension=dimension)]
    shown = result.groups[:MAX_ITEMS]
    for group in shown:
        label = " / ".join(group.label.values())
        line = f"- {label}: {fmt_number(_metric_value(group.metrics, 'task_count'), 'count')}"
        share = _metric_value(group.metrics, "share_pct")
        if share is not None:
            line += f" ({fmt_number(share, 'pct')}%)"
        overdue = _metric_value(group.metrics, "overdue_count")
        if overdue:
            line += f", {fmt_number(overdue, 'count')} {t('ta.tpl.overdue_inline', lang=lang)}"
        lines.append(line)
    return lines + _more(lang, result.group_count_total, len(shown))


def _row_line(row: RowResult, lang: str, year: int | None, timed: bool) -> str:
    parts = [row.status_label]
    if row.priority_label:
        parts.append(row.priority_label)
    if row.due_at:
        parts.append(f"{t('ta.tpl.due', lang=lang)} {short_date(row.due_at, lang, current_year=year, with_time=timed)}")
    if row.days_overdue:
        parts.append(f"{row.days_overdue} {t('ta.tpl.days_overdue', lang=lang)}")
    if row.idle_days is not None:
        parts.append(f"{t('ta.tpl.idle', lang=lang)} {row.idle_days} {t('ta.tpl.days', lang=lang)}")
    if row.progress_pct is not None:
        parts.append(f"{fmt_number(row.progress_pct, 'pct')}%")
    if row.site_name:
        parts.append(f"{t('ta.tpl.at', lang=lang)} {row.site_name}")
    return f"- {row.title} — {_join(lang, parts)}"


def _subtask_line(row: SubtaskRow, lang: str, year: int | None, timed: bool) -> str:
    parts = [row.status_label]
    if row.due_at:
        parts.append(f"{t('ta.tpl.due', lang=lang)} {short_date(row.due_at, lang, current_year=year, with_time=timed)}")
    if row.days_overdue:
        parts.append(f"{row.days_overdue} {t('ta.tpl.days_overdue', lang=lang)}")
    if row.assignee:
        parts.append(row.assignee)
    return f"- {row.title} — {_join(lang, parts)}"


def _render_list(result: ResultSet, lang: str, year: int | None, timed: bool) -> list[str]:
    lines = [t("ta.tpl.list_header", lang=lang, n=result.row_count_total,
               interpretation=_trim_period(result.interpretation))]
    if result.subject == "subtask":
        shown = result.subtask_rows[:MAX_ITEMS]
        lines += [_subtask_line(r, lang, year, timed) for r in shown]
    else:
        shown = result.rows[:MAX_ITEMS]
        lines += [_row_line(r, lang, year, timed) for r in shown]
    return lines + _more(lang, result.row_count_total, len(shown))


def _render_detail(detail: DetailResult, lang: str, year: int | None, timed: bool) -> list[str]:
    task = detail.task
    date = lambda iso: short_date(iso, lang, current_year=year, with_time=timed)  # noqa: E731
    lines = [task.title, t("ta.tpl.detail.status", lang=lang, value=task.status_label)]
    if task.due_at:
        if task.days_overdue:
            lines.append(t("ta.tpl.detail.due_overdue", lang=lang, date=date(task.due_at), days=task.days_overdue))
        else:
            lines.append(t("ta.tpl.detail.due", lang=lang, date=date(task.due_at)))
    if task.progress_pct is not None:
        if detail.subtasks_total:
            done, total, unit = detail.subtasks_done, detail.subtasks_total, "ta.tpl.detail.unit_subtasks"
        else:
            done, total, unit = detail.checklist_done, detail.checklist_total, "ta.tpl.detail.unit_checklist"
        lines.append(t("ta.tpl.detail.progress", lang=lang, pct=fmt_number(task.progress_pct, "pct"), done=done,
                       total=total, unit=t(unit, lang=lang)))
    if detail.checklist_total:
        lines.append(t("ta.tpl.detail.checklist", lang=lang, done=detail.checklist_done, total=detail.checklist_total))
    if detail.last_activity_at:
        lines.append(t("ta.tpl.detail.last_activity", lang=lang, date=date(detail.last_activity_at)))
    if detail.status_since:
        lines.append(t("ta.tpl.detail.status_since", lang=lang, date=date(detail.status_since)))
    if detail.subtasks:
        lines.append(t("ta.tpl.detail.subtasks", lang=lang))
        lines += [_subtask_line(s, lang, year, timed) for s in detail.subtasks[:MAX_ITEMS]]
    return lines


def _render_block(result: ResultSet, lang: str, year: int | None) -> str:
    timed = wants_time(result)
    if result.yes_no is not None:           # a yes/no answer is never replaced by the "nothing found" sentence
        lines = _render_metric(result, lang)
    elif result.shape == "detail" and result.detail is not None:
        lines = _render_detail(result.detail, lang, year, timed)
    elif result.row_count_total == 0 and not result.groups:
        lines = [t("ta.empty.no_tasks", lang=lang, interpretation=_trim_period(result.interpretation))]
    elif result.shape == "metric":
        lines = _render_metric(result, lang)
    elif result.shape == "breakdown":
        lines = _render_breakdown(result, lang)
    else:
        lines = _render_list(result, lang, year, timed)
    if result.section and has_key(f"ta.tpl.section.{result.section}"):
        lines.insert(0, t(f"ta.tpl.section.{result.section}", lang=lang))
    return "\n".join(lines)


def render_results(results: Sequence[ResultSet], language: str) -> str:
    year = current_year(results)
    blocks = [_render_block(r, language, year) for r in results]
    assumptions: list[str] = []
    caveats: list[str] = []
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
    for notes in (assumptions, caveats):
        unique = list(dict.fromkeys(notes))
        if unique:
            blocks.append(" ".join(unique))
    return "\n\n".join(blocks)


def render_message(key: str, language: str, **params: Any) -> str:
    """i18n.t wrapper; an `options` list of EntityRef is turned into numbered lines first."""
    if "options" in params and not isinstance(params["options"], str):
        params["options"] = format_options(params["options"], language)
    return t(key, lang=language, **params)
