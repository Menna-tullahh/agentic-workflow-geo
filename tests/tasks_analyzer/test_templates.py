import re
from pathlib import Path

import pytest

from app.core import i18n
from app.modules.tasks_analyzer.answering.templates import render_message, render_results
from app.modules.tasks_analyzer.models.resolved import EntityRef
from app.modules.tasks_analyzer.semantic.catalog import DIMENSIONS, METRICS
from tests.helpers.results import caveat, detail, group, metric, result, row, subtask

TASK_LINE_EN = "- Task {i} — On hold, High, due 28 Sep, 5 days overdue, at Site A"
TASK_LINE_AR = "- Task {i} — On hold، High، تستحق 28 سبتمبر، 5 أيام تأخير، في Site A"


def _metric():
    return result("metric", totals=[metric("task_count", 12), metric("completion_rate", 33.333, "pct"),
                                    metric("avg_days_overdue", 4.0, "days")], row_count_total=12)


def _yes_no():
    return result("metric", yes_no=True, totals=[metric("task_count", 3)], row_count_total=3,
                  interpretation="Overdue tasks")


def _breakdown():
    return result("breakdown", totals=[metric("task_count", 10)], row_count_total=10, group_count_total=3,
                  groups=[group("On hold", 6, share=60.0, overdue=2), group("Pending", 4, share=40.0, overdue=0)],
                  defaults_applied=["open_only", "default_group_by"])


def _list():
    return result("list", rows=[row(i) for i in range(1, 13)], row_count_total=14, interpretation="Overdue tasks",
                  caveats=[caveat("rows_capped", kept=500, total=900)])


def test_template_shapes_en():
    assert render_results([_metric()], "en") == "Tasks: 12\nCompletion rate: 33.3%\nAverage days overdue: 4 days"
    assert render_results([_yes_no()], "en") == "Yes.\nOverdue tasks: 3"
    assert render_results([_breakdown()], "en") == (
        "Open tasks, by status:\n- On hold: 6 (60.0%), 2 overdue\n- Pending: 4 (40.0%)\n…and 1 more.\n\n"
        "I looked at open (not completed) tasks. I grouped the results by status.")
    expected_rows = "\n".join(TASK_LINE_EN.format(i=i) for i in range(1, 11))
    assert render_results([_list()], "en") == (
        f"14 tasks: Overdue tasks\n{expected_rows}\n…and 4 more.\n\nI analyzed the first 500 of 900 tasks.")
    assert render_results([result("list", interpretation="Overdue tasks at Site Z.")], "en") == (
        "I didn't find any tasks matching: Overdue tasks at Site Z.")
    assert render_results([result("detail", detail=detail(), row_count_total=1)], "en") == "\n".join([
        "Task 1", "Status: On hold", "Due: 28 Sep (5 days overdue)", "Progress: 50.0% (1/2 subtasks)",
        "Checklist: 3/4", "Last activity: 1 Oct", "In this status since: 20 Sep", "Subtasks:",
        "- Sub 1 — Pending, due 5 Oct, Omar", "- Sub 2 — Pending, due 5 Oct, 2 days overdue, Omar"])


def test_template_shapes_ar():
    assert render_results([_metric()], "ar") == "عدد المهام: 12\nنسبة الإنجاز: 33.3%\nمتوسط أيام التأخير: 4 يوم"
    assert render_results([_yes_no()], "ar") == "نعم.\nOverdue tasks: 3"
    assert render_results([_breakdown()], "ar") == (
        "Open tasks، حسب الحالة:\n- On hold: 6 (60.0%), 2 متأخرة\n- Pending: 4 (40.0%)\n…و1 أخرى.\n\n"
        "اعتمدت على المهام المفتوحة (غير المكتملة). جمعت النتائج حسب الحالة.")
    expected_rows = "\n".join(TASK_LINE_AR.format(i=i) for i in range(1, 11))
    assert render_results([_list()], "ar") == (
        f"14 مهمة: Overdue tasks\n{expected_rows}\n…و4 أخرى.\n\nحللت أول 500 مهمة من أصل 900.")
    assert render_results([result("list", interpretation="Overdue tasks at Site Z.")], "ar") == (
        "لم أجد أي مهام مطابقة: Overdue tasks at Site Z.")
    assert render_results([result("detail", detail=detail(), row_count_total=1)], "ar") == "\n".join([
        "Task 1", "الحالة: On hold", "الاستحقاق: 28 سبتمبر (متأخرة 5 يوم)", "نسبة الإنجاز: 50.0% (1/2 مهام فرعية)",
        "قائمة التحقق: 3/4", "آخر نشاط: 1 أكتوبر", "في هذه الحالة منذ: 20 سبتمبر", "المهام الفرعية:",
        "- Sub 1 — Pending، تستحق 5 أكتوبر، Omar", "- Sub 2 — Pending، تستحق 5 أكتوبر، 2 أيام تأخير، Omar"])


def test_template_summary_sections_and_blank_line_separation():
    rs = [result("metric", section="headline", totals=[metric("task_count", 5)], row_count_total=5),
          result("breakdown", section="status", groups=[group("On hold", 5)], group_count_total=1, row_count_total=5)]
    assert render_results(rs, "en") == "Overview\nTasks: 5\n\nBy status\nOpen tasks, by status:\n- On hold: 5"
    assert render_results(rs, "ar").startswith("نظرة عامة\nعدد المهام: 5\n\nحسب الحالة\n")


def test_template_yes_no_is_not_replaced_by_empty_sentence():
    no = result("metric", yes_no=False, totals=[metric("task_count", 0)], row_count_total=0,
                interpretation="Overdue tasks")
    assert render_results([no], "en") == "No.\nOverdue tasks: 0"


def test_template_subtask_list_and_dates_with_year():
    r = result("list", subject="subtask", subtask_rows=[subtask(1, due_at="2025-01-02T09:00", days_overdue=3)],
               row_count_total=1, interpretation="Subtasks of Task 1")
    assert render_results([r], "en") == (
        "1 tasks: Subtasks of Task 1\n- Sub 1 — Pending, due 2 Jan 2025, 3 days overdue, Omar")


def test_template_has_no_markdown_or_ids():
    text = render_results([_list(), _breakdown(), result("detail", detail=detail(), row_count_total=1)], "en")
    for bad in ("**", "#", "|", "`", "ROW-ID", "SUB-ID"):
        assert bad not in text


def test_render_message_options():
    options = [EntityRef(kind="site", id="s1", name="acuanix-el higaz", count=101), EntityRef(kind="site", id="s2", name="El Higaz", count=None)]
    en = render_message("ta.clarify.which_site", "en", options=options, name="higaz")
    assert "1. acuanix-el higaz (101 tasks)" in en and "\n2. El Higaz" in en
    ar = render_message("ta.clarify.which_site", "ar", options=options, name="higaz")
    assert "1. acuanix-el higaz (101 مهمة)" in ar
    assert render_message("ta.error.unexpected", "en") == i18n.t("ta.error.unexpected", lang="en")


# --- every ta.* key used by P03-P09 exists in EN and AR -------------------------------------------------------

ROOT = Path(__file__).resolve().parents[2] / "app" / "modules" / "tasks_analyzer"
LITERAL_KEY = re.compile(r"[\"'](ta\.[a-z_]+(?:\.[a-z_]+)+)[\"']")

REQUIRED_FAMILIES = (
    [f"ta.metric.{name}" for name in METRICS]
    + [f"ta.dim.{name}" for name in DIMENSIONS]
    + [f"ta.assume.{c}" for c in ("open_only", "drafts_excluded", "me_is_all", "default_group_by", "default_limit")]
    + [f"ta.caveat.{c}" for c in ("rows_incomplete", "rows_capped", "enrichment_capped", "enrichment_partial",
                                  "stale_unknown", "completion_time_unknown", "site_name_duplicated",
                                  "employee_name_duplicated", "slow_site_lookup")]
    + [f"ta.def.{c}" for c in ("overdue_api_flag", "stale", "progress_subtasks_else_checklist", "scheduled_overlap",
                               "week_starts_sunday", "drafts_excluded", "exact_statuses", "completed_at_from_activity",
                               "assignee_multi_count", "aggregate_counts")]
    + [f"ta.tpl.section.{c}" for c in ("status", "headline", "today", "in_review", "by_priority", "oldest",
                                       "due_soon", "stale")]
    + [f"ta.oos.{c}" for c in ("not_tasks", "other", "trend_history", "write_action")]
    + [f"ta.error.{c}" for c in ("no_access", "unavailable", "bad_request", "unexpected")]
)


def _literal_keys() -> set[str]:
    keys: set[str] = set()
    for path in ROOT.rglob("*.py"):
        keys.update(LITERAL_KEY.findall(path.read_text(encoding="utf-8")))
    return keys


@pytest.mark.parametrize("key", sorted(set(REQUIRED_FAMILIES) | _literal_keys()))
def test_required_i18n_keys_exist_in_en_and_ar(key):
    entry = i18n._STRINGS.get(key)
    assert entry is not None, f"{key} missing"
    assert entry.get("en") and entry.get("ar"), f"{key} needs both en and ar"


def test_literal_key_scan_finds_keys():
    assert len(_literal_keys()) >= 20      # guards the scan itself from silently matching nothing
