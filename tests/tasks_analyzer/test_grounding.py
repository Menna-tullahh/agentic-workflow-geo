from app.modules.tasks_analyzer.answering.formatting import clean_follow_ups, fmt_number, plain_text, short_date
from app.modules.tasks_analyzer.answering.grounding import allowed_numbers, check, check_claims, evidence_of, extract_numbers
from tests.helpers.results import group, metric, result, row, subtask, detail


def test_extract_numbers():
    assert extract_numbers("12 tasks, 33.3% and ٥ days") == ["12", "33.3", "5"]
    assert extract_numbers("1,234") == ["1234"]
    assert extract_numbers("33,3") == ["33.3"]


def test_extract_numbers_ignores_digits_inside_words_and_codes():
    assert extract_numbers("Site A2 and task-7b") == []
    assert extract_numbers("v1.2.3") == []


def test_grounding_pass():
    payload = '{"totals": {"task_count": 12, "completion_rate": 33.3}}'
    assert check("12 tasks, 33 percent done (33.3%).", payload, max_ordinal=10) == []   # 33.3 → "33" is a rounding
    assert check("The first 3 are urgent.", payload, max_ordinal=10) == []              # list positions are allowed


def test_grounding_catches_invented_number():
    payload = '{"totals": {"task_count": 12}}'
    assert check("There are 12 tasks and 47 are late.", payload, max_ordinal=10) == ["47"]
    assert check("47 and 47 again", payload, max_ordinal=10) == ["47"]     # deduped


def test_allowed_numbers_contains_roundings_and_ordinals():
    allowed = allowed_numbers('{"x": 33.333}', max_ordinal=3)
    assert {"33.333", "33", "33.3", "1", "2", "3"} <= allowed
    assert "4" not in allowed


def test_grounding_arabic_digits_in_answer():
    assert check("لدينا ١٢ مهمة", '{"n": 12}', max_ordinal=10) == []
    assert check("لدينا ٤٧ مهمة", '{"n": 12}', max_ordinal=10) == ["47"]


def test_plain_text_cleanup():
    out = plain_text("**Yes** — # Title\n\n\n\n- a")
    assert out == "Yes — Title\n\n- a"
    assert "*" not in out and "#" not in out and "\n\n\n" not in out and "- a" in out


def test_plain_text_removes_other_markdown():
    text = "# Heading\n* bullet\n- keep\n`code` and __bold__\n| a | b |\n|---|---|\n| 1 | 2 |"
    out = plain_text(text)
    for bad in ("#", "`", "__", "|", "---", "*"):
        assert bad not in out
    assert "- keep" in out and "bullet" in out and "Heading" in out


def test_plain_text_cut_at_line_boundary():
    text = "\n".join(f"- line number {i:04d}" for i in range(300))
    out = plain_text(text)
    assert len(out) <= 1500
    assert out.splitlines()[-1].startswith("- line number ") and len(out.splitlines()[-1]) == len("- line number 0000")


def test_followups_limits():
    out = clean_follow_ups(["x" * 120] * 5)
    assert len(out) == 3 and all(len(item) <= 80 for item in out)
    assert clean_follow_ups(["", "  ", "ok?"]) == ["ok?"]


def test_short_date_and_numbers():
    assert short_date("2026-10-03T14:00", "en", current_year=2026) == "3 Oct"
    assert short_date("2026-10-03T14:00", "ar", current_year=2026) == "3 أكتوبر"
    assert short_date("2025-12-31T14:00", "en", current_year=2026) == "31 Dec 2025"
    assert short_date("2026-10-03T14:00", "en", current_year=2026, with_time=True) == "3 Oct 14:00"
    assert short_date(None, "en") == ""
    assert fmt_number(12.0, "count") == "12" and fmt_number(33.333, "pct") == "33.3" and fmt_number(None, "pct") == "–"



def test_extract_numbers_understands_arabic_separators():
    assert extract_numbers("نسبة الإنجاز ٥٣٫٩٪ من ١٬٢٣٤ مهمة") == ["53.9", "1234"]


# ------------------------------------------------------------------ check_claims


COUNT_34 = [result("metric", totals=[metric("task_count", 34)], row_count_total=34)]


def test_the_real_failure_no_tasks_next_to_a_total_of_34():
    assert check_claims("There are no tasks in progress.", COUNT_34) == ["missing_figures"]
    assert check_claims("There are 34 tasks in progress.", COUNT_34) == []
    assert check_claims("يوجد ٣٤ مهمة قيد التنفيذ.", COUNT_34) == []             # Arabic digits count too


def test_zero_totals_need_no_figure():
    zero = [result("metric", totals=[metric("task_count", 0)], row_count_total=0)]
    assert check_claims("There are no tasks in progress.", zero) == []
    assert check_claims("I didn't find any tasks.", [result("list", interpretation="Overdue tasks")]) == []


def test_roundings_count_as_stating_the_figure():
    rate = [result("metric", totals=[metric("completion_rate", 53.94, "pct")], row_count_total=269)]
    assert check_claims("About 54% of the tasks are completed.", rate) == []
    assert check_claims("53.9% are completed.", rate) == []
    assert check_claims("Most tasks are completed.", rate) == ["missing_figures"]


def test_lists_and_breakdowns_are_recognized_by_titles_labels_or_counts():
    listing = [result("list", rows=[row(1, title="Fix the gate"), row(2, title="Paint the hall")], row_count_total=2)]
    assert check_claims("- Fix the gate — On hold", listing) == []                # a title is enough
    assert check_claims("Two tasks match.", listing) == ["missing_figures"]
    breakdown = [result("breakdown", groups=[group("On hold", 6), group("Pending", 4)], group_count_total=2)]
    assert check_claims("Most are on hold.", breakdown) == []                     # a group label is enough
    assert check_claims("6 are waiting.", breakdown) == []                        # so is a group count
    assert check_claims("Nothing matched.", breakdown) == ["missing_figures"]
    subtasks = [result("list", subject="subtask", subtask_rows=[subtask(1, title="Wire the panel")], row_count_total=1)]
    assert check_claims("Wire the panel is overdue.", subtasks) == []


def test_a_detail_is_recognized_by_its_task_title():
    one = [result("detail", detail=detail(task=row(1, title="Task with everything", progress_pct=None)), row_count_total=1)]
    assert check_claims("Task with everything is on hold.", one) == []


def test_short_titles_do_not_count_as_evidence():
    tiny = [result("list", rows=[row(1, title="aa")], row_count_total=1)]
    assert evidence_of(tiny).words == []
    assert check_claims("aa", tiny) == ["missing_figures"]                       # the title alone is not evidence
    assert check_claims("1 task: aa", tiny) == []                                 # the count is


def test_yes_no_polarity():
    yes = [result("metric", yes_no=True, totals=[metric("task_count", 6)], row_count_total=6)]
    no = [result("metric", yes_no=False, totals=[metric("task_count", 0)], row_count_total=0)]
    assert check_claims("Yes, 6 tasks are on hold.", yes) == []
    assert check_claims("No, but 6 tasks are on hold.", yes) == ["yes_no_mismatch"]
    assert check_claims("نعم، توجد 6 مهام معلقة.", yes) == []
    assert check_claims("لا توجد مهام معلقة.", yes) == ["missing_figures", "yes_no_mismatch"]
    assert check_claims("No, there are none.", no) == []
    assert check_claims("Yes.", no) == ["yes_no_mismatch"]
    assert check_claims("There are 6 tasks on hold.", yes) == []                  # no Yes/No word: not judged


def test_evidence_summary_names_the_figures():
    data = [result("breakdown", totals=[metric("task_count", 10)], groups=[group("On hold", 6)], group_count_total=1)]
    assert evidence_of(data).summary == ["task_count = 10", "On hold: 6"]
