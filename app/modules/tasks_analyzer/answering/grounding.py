"""Groundedness check: every number in the answer must exist in the data it was written from."""
from __future__ import annotations

import re

from app.modules.tasks_analyzer.understanding.preprocess import ARABIC_DIGITS

_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?(?![\w])")
_THOUSANDS = re.compile(r"^\d{1,3}(?:,\d{3})+$")
TOLERANCE = 0.05


def _normalize(raw: str) -> str:
    if _THOUSANDS.match(raw):  # 1,234 → 1234
        return raw.replace(",", "")
    return raw.replace(",", ".")  # 33,3 → 33.3


def extract_numbers(text: str) -> list[str]:
    """The numbers in a text as normalized strings. Arabic-Indic digits are translated first."""
    return [_normalize(m.group(0)) for m in _NUMBER.finditer(text.translate(ARABIC_DIGITS))]


def _trim(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def allowed_numbers(payload_json: str, *, max_ordinal: int) -> set[str]:
    """Every number in the payload, each also rounded to 0 and 1 decimals, plus 1…max_ordinal (list positions)."""
    allowed: set[str] = set()
    for number in extract_numbers(payload_json):
        value = float(number)
        allowed.update((number, _trim(round(value)), _trim(round(value, 1))))
    allowed.update(str(n) for n in range(1, max_ordinal + 1))
    return allowed


def check(answer_text: str, payload_json: str, *, max_ordinal: int) -> list[str]:
    """The numbers of the answer that are NOT in the data ([] = grounded). A number matches within ±0.05."""
    allowed = [float(a) for a in allowed_numbers(payload_json, max_ordinal=max_ordinal)]
    bad: list[str] = []
    for number in extract_numbers(answer_text):
        value = float(number)
        if not any(abs(value - a) <= TOLERANCE for a in allowed) and number not in bad:
            bad.append(number)
    return bad
