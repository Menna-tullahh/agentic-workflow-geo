"""ResultSet → generic report blocks (app/reporting) for the PDF export, and the history entry of one answer.

Everything here is display text in the answer's language; ids never leave the module (D-21)."""
from __future__ import annotations

from typing import Sequence

from app.core.i18n import has_key, t
from app.modules.tasks_analyzer.answering.formatting import fmt_number, short_date
from app.modules.tasks_analyzer.answering.payload import build_payload, current_year, wants_time
from app.modules.tasks_analyzer.models.result import DetailResult, MetricValue, ResultSet, RowResult, SubtaskRow
from app.reporting.blocks import (
    BarItem,
    BarsBlock,
    KpiBlock,
    KpiItem,
    NotesBlock,
    ReportBlock,
    TableBlock,
    TextBlock,
)
from app.reporting.history import HistoryEntry, new_entry_id

MODULE = "tasks_analyzer"


def _value(metric: MetricValue, lang: str) -> str:
    text = fmt_number(metric.value, metric.unit)
    if metric.value is not None:
        if metric.unit == "pct":
            text += "%"
        elif metric.unit == "days":
            text += f" {t('ta.tpl.days', lang=lang)}"
    return text


def _metric_label(name: str, lang: str) -> str:
    return t(f"ta.metric.{name}", lang=lang) if has_key(f"ta.metric.{name}") else name


def _col(name: str, lang: str) -> str:
    return t(f"ta.report.col.{name}", lang=lang)


def _num(value: float | int | None) -> str:
    return "" if value is None else fmt_number(value, "count")


def _title(result: ResultSet, lang: str) -> str:
    interpretation = result.interpretation.rstrip().rstrip(".")
    if result.section and has_key(f"ta.tpl.section.{result.section}"):
        return f"{t(f'ta.tpl.section.{result.section}', lang=lang)} — {interpretation}"
    return interpretation


def _metric_blocks(result: ResultSet, lang: str, title: str) -> list[ReportBlock]:
    if result.yes_no is not None:
        count = next((m for m in result.totals if m.name == "task_count"), None)
        lines = [t("ta.tpl.yes" if result.yes_no else "ta.tpl.no", lang=lang)]
        if count is not None:
            lines.append(f"{_metric_label('task_count', lang)}: {_value(count, lang)}")
        return [TextBlock(title=title, lines=lines)]
    return [KpiBlock(title=title, items=[KpiItem(label=_metric_label(m.name, lang), value=_value(m, lang))
                                         for m in result.totals])]


def _breakdown_blocks(result: ResultSet, lang: str, title: str, max_rows: int) -> list[ReportBlock]:
    groups = result.groups[:max_rows]
    dims = list(groups[0].key)
    names = [m.name for m in groups[0].metrics]
    columns = [t(f"ta.dim.{d}", lang=lang).capitalize() for d in dims] + [_metric_label(n, lang) for n in names]
    rows = []
    for group in groups:
        by_name = {m.name: m for m in group.metrics}
        rows.append([group.label.get(d, "") for d in dims]
                    + [_value(by_name[n], lang) if n in by_name else "" for n in names])
    blocks: list[ReportBlock] = [TableBlock(title=title, columns=columns, rows=rows,
                                            total_rows=max(result.group_count_total, len(rows)))]
    bar_metric = "task_count" if "task_count" in names else names[0] if names else None
    if bar_metric is not None and len(groups) > 1:
        items = []
        for group in groups:
            metric = next((m for m in group.metrics if m.name == bar_metric), None)
            if metric is not None and metric.value is not None:
                items.append(BarItem(label=" / ".join(group.label.values()), value=float(metric.value),
                                     display=_value(metric, lang)))
        if items:
            blocks.append(BarsBlock(title=_metric_label(bar_metric, lang), items=items))
    return blocks


_OPTIONAL_ROW_COLUMNS = (
    ("days_overdue", lambda r: r.days_overdue),
    ("idle_days", lambda r: r.idle_days),
    ("days_in_status", lambda r: r.days_in_status),
    ("progress", lambda r: r.progress_pct),
)


def _task_rows(rows: Sequence[RowResult], lang: str, year: int | None, timed: bool,
               title: str | None, total: int) -> TableBlock:
    optional = [(name, get) for name, get in _OPTIONAL_ROW_COLUMNS if any(get(r) is not None for r in rows)]
    show_completed = any(r.completed_at for r in rows)
    columns = [_col(c, lang) for c in ("task", "status", "priority", "due", "site", "assignees")]
    columns += [_col(name, lang) for name, _ in optional]
    if show_completed:
        columns.append(_col("completed", lang))
    out = []
    for r in rows:
        cells = [r.title, r.status_label, r.priority_label or "", short_date(r.due_at, lang, current_year=year,
                 with_time=timed), r.site_name or "", ", ".join(r.assignees)]
        for name, get in optional:
            value = get(r)
            cells.append(f"{fmt_number(value, 'pct')}%" if name == "progress" and value is not None else _num(value))
        if show_completed:
            cells.append(short_date(r.completed_at, lang, current_year=year, with_time=timed))
        out.append(cells)
    return TableBlock(title=title, columns=columns, rows=out, total_rows=max(total, len(out)))


def _subtask_rows(rows: Sequence[SubtaskRow], lang: str, year: int | None, timed: bool,
                  title: str | None, total: int) -> TableBlock:
    columns = [_col(c, lang) for c in ("subtask", "parent", "status", "due", "assignee", "days_overdue")]
    out = [[r.title, r.parent_title, r.status_label, short_date(r.due_at, lang, current_year=year, with_time=timed),
            r.assignee or "", _num(r.days_overdue)] for r in rows]
    return TableBlock(title=title, columns=columns, rows=out, total_rows=max(total, len(out)))


def _detail_blocks(detail: DetailResult, lang: str, year: int | None, timed: bool, title: str,
                   max_rows: int) -> list[ReportBlock]:
    task = detail.task
    date = lambda iso: short_date(iso, lang, current_year=year, with_time=timed)  # noqa: E731
    pairs = [
        (_col("task", lang), task.title), (_col("status", lang), task.status_label),
        (_col("priority", lang), task.priority_label), (_col("due", lang), date(task.due_at)),
        (_col("days_overdue", lang), _num(task.days_overdue)), (_col("site", lang), task.site_name),
        (_col("assignees", lang), ", ".join(task.assignees)), (_col("lead", lang), task.lead_name),
        (_col("progress", lang), f"{fmt_number(task.progress_pct, 'pct')}%" if task.progress_pct is not None else ""),
        (t("ta.report.subtasks", lang=lang),
         f"{detail.subtasks_done}/{detail.subtasks_total}" if detail.subtasks_total else ""),
        (t("ta.report.checklist", lang=lang),
         f"{detail.checklist_done}/{detail.checklist_total}" if detail.checklist_total else ""),
        (t("ta.report.last_activity", lang=lang), date(detail.last_activity_at)),
        (t("ta.report.status_since", lang=lang), date(detail.status_since)),
    ]
    blocks: list[ReportBlock] = [TableBlock(title=title, columns=[_col("field", lang), _col("value", lang)],
                                            rows=[[k, v] for k, v in pairs if v])]
    if detail.subtasks:
        blocks.append(_subtask_rows(detail.subtasks[:max_rows], lang, year, timed, t("ta.report.subtasks", lang=lang),
                                    len(detail.subtasks)))
    return blocks


def _notes(result: ResultSet, lang: str) -> list[str]:
    """Assumptions, caveats and definitions, worded as in the answer. "I'm showing the first N" is left out: the
    tables say how many rows they show."""
    trimmed = result.model_copy(update={"defaults_applied": [c for c in result.defaults_applied
                                                             if c != "default_limit"]})
    payload = build_payload(question="", language=lang, scope_sentence="", results=[trimmed])
    return [*payload["assumptions"], *payload["caveats"], *payload["definitions"]]


def to_report_blocks(result: ResultSet, language: str, *, max_rows: int, year: int | None = None) -> list[ReportBlock]:
    lang = language
    title = _title(result, lang)
    timed = wants_time(result)
    blocks: list[ReportBlock]
    if result.yes_no is not None or result.shape == "metric":
        blocks = _metric_blocks(result, lang, title)
    elif result.shape == "detail" and result.detail is not None:
        blocks = _detail_blocks(result.detail, lang, year, timed, title, max_rows)
    elif result.row_count_total == 0 and not result.groups:
        blocks = [TextBlock(title=title, lines=[t("ta.empty.no_tasks", lang=lang,
                                                  interpretation=result.interpretation.rstrip().rstrip("."))])]
    elif result.shape == "breakdown" and result.groups:
        blocks = _breakdown_blocks(result, lang, title, max_rows)
    elif result.subject == "subtask":
        blocks = [_subtask_rows(result.subtask_rows[:max_rows], lang, year, timed, title, result.row_count_total)]
    else:
        blocks = [_task_rows(result.rows[:max_rows], lang, year, timed, title, result.row_count_total)]
    notes = _notes(result, lang)
    if notes:
        blocks.append(NotesBlock(title=t("ta.report.notes", lang=lang), lines=notes))
    return blocks


def history_entry(*, question: str, language: str, answer_text: str, results: Sequence[ResultSet], asked_at: str,
                  max_rows: int) -> HistoryEntry:
    year = current_year(results)
    blocks = [block for r in results for block in to_report_blocks(r, language, max_rows=max_rows, year=year)]
    return HistoryEntry(id=new_entry_id(), module=MODULE, asked_at=asked_at,
                        language="ar" if language == "ar" else "en", question=question, answer_text=answer_text,
                        blocks=blocks, data_as_of=results[0].data_as_of if results else None)
