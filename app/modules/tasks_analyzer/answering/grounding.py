"""Groundedness checks of the answer.

1. `check`: every number in the answer must exist in the data it was written from.
2. `check_claims`: what the number check cannot see. An answer to data that is NOT empty must state some of it (a
   real answer was "There are no tasks in progress." next to a total of 34: no number, so nothing to refuse), and a
   yes/no answer must not say the opposite of the data.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Sequence

from app.modules.tasks_analyzer.models.result import ResultSet
from app.modules.tasks_analyzer.understanding.preprocess import ARABIC_DIGITS

_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?(?![\w])")
_THOUSANDS = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_ARABIC_SEPARATORS = str.maketrans({"٫": ".", "٬": ","})   # Arabic decimal and thousands separators
TOLERANCE = 0.05
EVIDENCE_ITEMS = 10          # rows / groups an answer can show
MIN_WORD_CHARS = 3           # shorter titles or labels are too likely to appear by chance
_YES = frozenset({"yes", "نعم"})
_NO = frozenset({"no", "لا"})


def _normalize(raw: str) -> str:
    if _THOUSANDS.match(raw):  # 1,234 → 1234
        return raw.replace(",", "")
    return raw.replace(",", ".")  # 33,3 → 33.3


def extract_numbers(text: str) -> list[str]:
    """The numbers in a text as normalized strings. Arabic-Indic digits and separators are translated first."""
    plain = text.translate(ARABIC_DIGITS).translate(_ARABIC_SEPARATORS)
    return [_normalize(m.group(0)) for m in _NUMBER.finditer(plain)]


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


# --------------------------------------------------------------------------- claims


@dataclass(frozen=True)
class Evidence:
    """What a correct answer to these results can be recognized by."""
    numbers: list[float]     # non-zero figures: totals, group metrics, how many rows match
    words: list[str]         # task titles and group labels
    summary: list[str]       # the main figures, readable (for the retry note)


def _figure(value: float) -> str:
    return f"{value:g}"


def evidence_of(results: Sequence[ResultSet]) -> Evidence:
    numbers: list[float] = []
    words: list[str] = []
    summary: list[str] = []
    for result in results:
        for metric in result.totals:
            if metric.value:
                numbers.append(float(metric.value))
                summary.append(f"{metric.name} = {_figure(metric.value)}")
        for group in result.groups[:EVIDENCE_ITEMS]:
            label = " / ".join(group.label.values())
            words.append(label)
            values = [m for m in group.metrics if m.value]
            numbers.extend(float(m.value) for m in values)                         # type: ignore[arg-type]
            count = next((m.value for m in values if m.name == "task_count"), None)
            if count is not None:
                summary.append(f"{label}: {_figure(count)}")
        if result.shape == "list" and result.row_count_total:
            numbers.append(float(result.row_count_total))
            summary.append(f"{result.row_count_total} matching")
        words.extend(row.title for row in result.rows[:EVIDENCE_ITEMS])
        words.extend(sub.title for sub in result.subtask_rows[:EVIDENCE_ITEMS])
        if result.detail is not None:
            words.append(result.detail.task.title)
    words = [word.strip() for word in words if len(word.strip()) >= MIN_WORD_CHARS]
    return Evidence(numbers=numbers, words=list(dict.fromkeys(words)), summary=list(dict.fromkeys(summary))[:8])


def _mentions(text: str, evidence: Evidence) -> bool:
    allowed = [float(a) for a in allowed_numbers(json.dumps(evidence.numbers), max_ordinal=0)]
    if any(abs(float(n) - a) <= TOLERANCE for n in extract_numbers(text) for a in allowed):
        return True
    folded = text.casefold()
    return any(word.casefold() in folded for word in evidence.words)


def _first_word(text: str) -> str:
    match = re.search(r"[^\W\d_]+", text)
    return match.group(0).casefold() if match else ""


def check_claims(answer_text: str, results: Sequence[ResultSet]) -> list[str]:
    """Problems the number check cannot see ([] = fine):
    - `missing_figures`: the data is not empty, but the answer mentions none of it (no total, count, group or task);
    - `yes_no_mismatch`: the answer starts with Yes / No («نعم» / «لا») and the data says the opposite.
    Data with nothing in it (every total 0, no rows, no groups) needs no figure: "There are no tasks…" is right."""
    issues: list[str] = []
    evidence = evidence_of(results)
    if (evidence.numbers or evidence.words) and not _mentions(answer_text, evidence):
        issues.append("missing_figures")
    answers = [result.yes_no for result in results if result.yes_no is not None]
    if len(answers) == 1:
        word = _first_word(answer_text)
        if (word in _YES and answers[0] is False) or (word in _NO and answers[0] is True):
            issues.append("yes_no_mismatch")
    return issues
