"""ResultSet → report blocks, on real results of the end-to-end graph (fixtures, fake LLMs)."""
from app.modules.tasks_analyzer.models.result import ResultSet
from app.modules.tasks_analyzer.reporting import history_entry, to_report_blocks
from tests.helpers.e2e import ask, fewshot_output


def results_of(fs_id: str, **kwargs) -> tuple[list[ResultSet], str]:
    _, data, _ = ask(fs_id, **kwargs)
    assert data["kind"] == "analytics"
    return [ResultSet.model_validate(r) for r in data["results"]], data["language"]


def test_metric_becomes_kpis():
    (result,), lang = results_of("FS10")
    blocks = to_report_blocks(result, lang, max_rows=50)
    assert blocks[0].type == "kpis"
    assert {item.label: item.value for item in blocks[0].items}["Overdue"] == "123"


def test_breakdown_becomes_table_and_bars():
    (result,), lang = results_of("FS01")
    blocks = to_report_blocks(result, lang, max_rows=50)
    table, bars = blocks[0], blocks[1]
    assert table.type == "table" and table.columns[0] == "Status" and "Tasks" in table.columns
    assert len(table.rows) == len(result.groups) and table.total_rows == result.group_count_total
    assert bars.type == "bars" and len(bars.items) == len(result.groups)
    completed = next(i for i in bars.items if i.label == "Completed")
    assert completed.display == "145" and completed.value == 145


def test_list_rows_are_capped_and_the_total_kept():
    (result,), lang = results_of("FS11")
    blocks = to_report_blocks(result, lang, max_rows=2)
    table = blocks[0]
    assert table.type == "table" and table.columns[:2] == ["Task", "Status"]
    assert len(table.rows) == min(2, len(result.rows)) and table.total_rows == result.row_count_total
    assert "Days overdue" in table.columns
    assert all(r.id not in str(table.rows) for r in result.rows)          # ids never reach the report (D-21)


def test_detail_becomes_key_values_and_subtasks():
    output = fewshot_output("FS04", replace=("HVAC calibration", "Task with everything"))
    (result,), lang = results_of("FS04", output=output, text="How far along is Task with everything?")
    blocks = to_report_blocks(result, lang, max_rows=50)
    fields = dict(blocks[0].rows)
    assert fields["Task"] == "Task with everything" and fields["Status"] == "On hold"
    assert fields["Subtasks"] == f"{result.detail.subtasks_done}/3"
    assert blocks[1].type == "table" and len(blocks[1].rows) == 3


def test_yes_no_arabic_is_text():
    (result,), lang = results_of("FS08")
    block = to_report_blocks(result, lang, max_rows=50)[0]
    assert lang == "ar" and block.type == "text" and block.lines[0] == "نعم."


def test_history_entry_of_a_multi_section_answer():
    results, lang = results_of("FS09")
    entry = history_entry(question="ملخص", language=lang, answer_text="…", results=results,
                          asked_at="2026-10-03T05:00:00+00:00", max_rows=50)
    assert entry.language == "ar" and entry.module == "tasks_analyzer" and entry.data_as_of == results[0].data_as_of
    titles = [b.title for b in entry.blocks if b.type != "notes" and b.title]
    assert any(title.startswith("حسب الحالة") for title in titles)
    assert any(title.startswith("نظرة عامة") for title in titles)


def test_notes_skip_the_default_limit_sentence():
    (result,), lang = results_of("FS11")
    notes = [b for b in to_report_blocks(result, lang, max_rows=50) if b.type == "notes"]
    assert not any("I'm showing the first" in line for b in notes for line in b.lines)
