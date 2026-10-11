import json

from app.modules.tasks_analyzer.answering.payload import build_payload, payload_text
from tests.helpers.results import caveat, detail, group, metric, result, row, subtask


def _payload(results, lang="en"):
    return build_payload(question="q?", language=lang, scope_sentence="all company tasks", results=results)


def test_payload_has_no_ids():
    rs = [
        result("list", rows=[row(1), row(2)], row_count_total=2),
        result("list", subject="subtask", subtask_rows=[subtask(1)], row_count_total=1),
        result("detail", detail=detail(), row_count_total=1),
    ]
    text = payload_text(_payload(rs))
    for fact_id in ("ROW-ID-001", "ROW-ID-002", "SUB-ID-001", "SUB-ID-002"):
        assert fact_id not in text
    assert '"id"' not in text


def test_payload_structure_and_dropped_nones():
    payload = _payload([result("list", rows=[row(1)], row_count_total=1)])
    assert set(payload) == {"question", "language", "scope", "results", "assumptions", "caveats", "definitions"}
    assert payload["scope"] == "all company tasks"
    r = payload["results"][0]
    assert r["rows"][0] == {"title": "Task 1", "status": "On hold", "priority": "High", "due": "28 Sep",
                            "days_overdue": 5, "site": "Site A", "assignees": ["Omar"]}
    assert "detail" not in r and "yes_no" not in r


def test_payload_trims():
    r = result("list", rows=[row(i) for i in range(1, 26)], row_count_total=25,
               totals=[metric("task_count", 25)])
    b = result("breakdown", groups=[group(f"G{i}", i) for i in range(15)], group_count_total=15,
               totals=[metric("task_count", 120)])
    out = _payload([r, b])["results"]
    assert len(out[0]["rows"]) == 10 and out[0]["row_count_total"] == 25 and out[0]["totals"] == {"task_count": 25}
    assert len(out[1]["groups"]) == 10 and out[1]["group_count_total"] == 15 and out[1]["totals"] == {"task_count": 120}
    assert out[1]["groups"][0] == {"label": "G0", "metrics": {"task_count": 0}}


def test_payload_assumptions_caveats_definitions():
    r = result("breakdown", groups=[group("On hold", 3)], group_count_total=1, row_count_total=3,
               defaults_applied=["open_only", "drafts_excluded", "default_group_by", "default_sort"],
               caveats=[caveat("rows_capped", kept=500, total=900)],
               definitions_used=["stale_14d", "overdue_api_flag", "no_such_definition"])
    again = result("list", defaults_applied=["open_only"], caveats=[caveat("rows_capped", kept=500, total=900)])
    p = _payload([r, again])
    assert p["assumptions"] == ["I looked at open (not completed) tasks.", "Draft tasks are excluded.",
                                "I grouped the results by status."]          # default_sort has no key; deduped
    assert p["caveats"] == ["I analyzed the first 500 of 900 tasks."]
    assert p["definitions"][0] == "Stale means open with no activity or no status change for 14 days or more."
    assert len(p["definitions"]) == 2                                          # unknown code skipped


def test_payload_default_limit_only_when_truncated():
    shown = result("list", rows=[row(i) for i in range(1, 4)], row_count_total=3, defaults_applied=["default_limit"])
    cut = result("list", rows=[row(i) for i in range(1, 4)], row_count_total=30, defaults_applied=["default_limit"])
    assert _payload([shown])["assumptions"] == []
    assert _payload([cut])["assumptions"] == ["I'm showing the first 3."]


def test_payload_arabic_labels_and_dates():
    p = _payload([result("list", rows=[row(1)], row_count_total=1, defaults_applied=["open_only"])], "ar")
    assert p["results"][0]["rows"][0]["due"] == "28 سبتمبر"
    assert p["assumptions"] == ["اعتمدت على المهام المفتوحة (غير المكتملة)."]


def test_payload_year_and_time_rules():
    r = result("list", interpretation="Tasks due today", rows=[row(1, due_at="2026-10-03T14:00"),
                                                              row(2, due_at="2025-10-03T14:00")], row_count_total=2)
    rows = _payload([r])["results"][0]["rows"]
    assert rows[0]["due"] == "3 Oct 14:00" and rows[1]["due"] == "3 Oct 2025 14:00"
    plain = _payload([result("list", rows=[row(1, due_at="2026-10-03T14:00")], row_count_total=1)])
    assert plain["results"][0]["rows"][0]["due"] == "3 Oct"


def test_payload_text_is_stable_json():
    text = payload_text(_payload([result("metric", totals=[metric("task_count", 3)], row_count_total=3)], "ar"))
    assert json.loads(text)["language"] == "ar"
    assert "\\u" not in text                    # non-ASCII stays readable (ensure_ascii=False)


# ------------------------------------------------------------------ only the fields of the shape (after a real failure)


def test_a_count_result_carries_only_its_totals():
    # the LLM read `rows: []`, `groups: []` and `group_count_total: 0` as "nothing matched" and answered
    # "There are no tasks in progress." next to a total of 34: those fields are no longer sent for a count
    out = _payload([result("metric", totals=[metric("task_count", 34)], row_count_total=34,
                           interpretation="All tasks, in progress.")])["results"][0]
    assert out == {"shape": "metric", "interpretation": "All tasks, in progress.", "totals": {"task_count": 34}}


def test_lists_say_how_many_match_and_how_many_are_not_shown():
    out = _payload([result("list", rows=[row(i) for i in range(1, 13)], row_count_total=14)])["results"][0]
    assert set(out) == {"shape", "interpretation", "rows", "row_count_total", "more_rows"}
    assert len(out["rows"]) == 10 and out["row_count_total"] == 14 and out["more_rows"] == 4
    shown_all = _payload([result("list", rows=[row(1)], row_count_total=1)])["results"][0]
    assert "more_rows" not in shown_all
    subtasks = _payload([result("list", subject="subtask", subtask_rows=[subtask(1)], row_count_total=1)])["results"][0]
    assert set(subtasks) == {"shape", "interpretation", "subtasks", "row_count_total"}


def test_breakdowns_say_how_many_groups_are_not_shown():
    out = _payload([result("breakdown", groups=[group("On hold", 6), group("Pending", 4)], group_count_total=3,
                           totals=[metric("task_count", 11)])])["results"][0]
    assert set(out) == {"shape", "interpretation", "totals", "groups", "group_count_total", "more_groups"}
    assert out["more_groups"] == 1 and "rows" not in out


def test_an_empty_result_says_so_explicitly():
    empty_list = _payload([result("list", interpretation="Overdue tasks")])["results"][0]
    empty_breakdown = _payload([result("breakdown", interpretation="Overdue tasks")])["results"][0]
    assert empty_list == {"shape": "list", "interpretation": "Overdue tasks", "nothing_matched": True}
    assert empty_breakdown == {"shape": "breakdown", "interpretation": "Overdue tasks", "nothing_matched": True}
    zero = _payload([result("metric", totals=[metric("task_count", 0)])])["results"][0]
    assert "nothing_matched" not in zero and zero["totals"] == {"task_count": 0}   # a count of 0 is a real answer


def test_a_detail_result_carries_only_its_detail():
    out = _payload([result("detail", detail=detail(), row_count_total=1)])["results"][0]
    assert set(out) == {"shape", "interpretation", "detail"}


def test_yes_no_and_section_are_kept():
    out = _payload([result("metric", section="headline", yes_no=True, totals=[metric("task_count", 6)])])["results"][0]
    assert out["yes_no"] is True and out["section"] == "headline"
