from app.modules.tasks_analyzer.answering.formatting import clean_follow_ups, fmt_number, plain_text, short_date
from app.modules.tasks_analyzer.answering.grounding import allowed_numbers, check, extract_numbers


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
