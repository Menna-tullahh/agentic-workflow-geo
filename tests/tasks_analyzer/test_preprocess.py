from __future__ import annotations

from app.modules.tasks_analyzer.understanding.preprocess import detect_language, normalize_text


def test_normalize_text():
    assert normalize_text("كم ٣ مهام  ـمتأخرة") == "كم 3 مهام متأخرة"
    assert normalize_text("a" * 3000) == "a" * 2000
    assert len(normalize_text("a" * 3000)) == 2000


# ---- extras (not in the P03 test table) ----


def test_normalize_text_details():
    assert normalize_text("  how   many\n\ttasks  ") == "how many tasks"
    assert normalize_text("۱۲ and ٠٩") == "12 and 09"  # both Arabic-Indic digit blocks
    assert normalize_text("مــتأخرة") == "متأخرة"  # tatweel removed inside a word
    assert normalize_text("x" * 50, max_len=10) == "x" * 10
    assert normalize_text("") == ""


def test_detect_language():
    assert detect_language("كم مهمة overdue", None) == "ar"
    assert detect_language("how many", None) == "en"
    assert detect_language("123", "ar-EG") == "ar"


def test_detect_language_rules():
    # any Arabic letter makes it Arabic, however few (user decision, 2026-10-03)
    assert detect_language("Show me the tasks of أحمد", "en-US") == "ar"
    assert detect_language("How many tasks are overdue and what about مهام", None) == "ar"
    # only Latin letters: English, whatever the locale
    assert detect_language("how many tasks", "ar-EG") == "en"
    # no letters: the locale decides
    assert detect_language("123", None) == "en"
    assert detect_language("123", "en-US") == "en"
    assert detect_language("???", "ar") == "ar"
    assert detect_language("", "ar_SA") == "ar"
    # Arabic digits and punctuation are not letters
    assert detect_language("٣ ؟ ،", "en-US") == "en"
