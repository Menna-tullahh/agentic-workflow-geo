"""Deterministic clean-up of the user's message before the LLM sees it."""
from __future__ import annotations

import re
from typing import Literal

from app.core.language import is_arabic_locale

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_TATWEEL = "ـ"
_SPACES = re.compile(r"\s+")


def normalize_text(text: str, max_len: int = 2000) -> str:
    """Translate Arabic-Indic digits; remove tatweel (U+0640); collapse whitespace; strip; cut to max_len."""
    text = text.translate(ARABIC_DIGITS).replace(_TATWEEL, "")
    return _SPACES.sub(" ", text).strip()[:max_len]


def _is_arabic_letter(ch: str) -> bool:
    return ("؀" <= ch <= "ۿ" or "ݐ" <= ch <= "ݿ") and ch.isalpha()


def detect_language(text: str, locale: str | None) -> Literal["en", "ar"]:
    """Any Arabic letter (U+0600–U+06FF, U+0750–U+077F) → 'ar', however few (an Arabic question that contains an
    English term is still an Arabic question). Only ASCII letters → 'en'. No letters at all → 'ar' if the
    locale is Arabic, else 'en'."""
    if any(_is_arabic_letter(ch) for ch in text):
        return "ar"
    if any(ch.isascii() and ch.isalpha() for ch in text):
        return "en"
    return "ar" if is_arabic_locale(locale) else "en"
