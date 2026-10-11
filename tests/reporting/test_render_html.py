from app.reporting.render.html import build_view, render_html
from tests.reporting.helpers import all_blocks, entry, record


def test_every_block_type_is_rendered():
    html = render_html(record([entry(1, blocks=all_blocks()), entry(2)]))
    assert html.startswith("<!doctype html>") and 'dir="ltr"' in html
    for text in ("Analytics report", "2 questions", "Question 1", "Question number 2?", "Overview", "123",
                 "By status", "<th>Status</th>", "<td>Open</td>", "Showing 2 of 7.", "Any on hold?",
                 "Draft tasks are excluded.", "Answer 1.", "Second line."):
        assert text in html, text
    assert 'style="width: 100.0%"' in html and 'style="width: 50.0%"' in html      # bars relative to the largest


def test_times_are_local_to_the_export_timezone():
    html = render_html(record([entry(1)]))
    assert "Generated 2026-10-03 08:00" in html and "Data as of 2026-10-03 08:00" in html


def test_arabic_report_is_rtl():
    ar = entry(1, language="ar", question="كم عدد المهام المتأخرة؟")
    html = render_html(record([ar, entry(2)], language="ar"))
    assert '<html lang="ar" dir="rtl">' in html and "تقرير التحليلات" in html and "السؤال 1" in html
    assert 'lang="ar" dir="rtl"' in html and 'lang="en" dir="ltr"' in html      # each entry keeps its own direction


def test_user_text_is_escaped():
    html = render_html(record([entry(1, question="<script>alert(1)</script>")]))
    assert "<script>alert" not in html and "&lt;script&gt;" in html


def test_full_table_has_no_showing_line():
    view = build_view(record([entry(1, blocks=[all_blocks()[1].model_copy(update={"total_rows": 2})])]))
    assert "showing" not in view["entries"][0]["blocks"][0]
