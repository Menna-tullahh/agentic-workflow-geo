"""Is the message a request to export the conversation's analytics (as a PDF)? Deterministic, no LLM.

Checked before the understanding step, so an export never costs an LLM call and the P03 contract is untouched.
- "pdf" (any spelling, EN/AR) is enough on its own;
- otherwise an export verb (export / download / print / تصدير / تنزيل / طباعة …) must come with a word that points
  at what was already said (report, it, this, the answers, التقرير, ده, المحادثة …).
Arabic words are matched whole (an optional و/ف prefix and a pronoun suffix are allowed), so «مصدر» or «منزل» never
look like «صدر» / «نزل»."""
from __future__ import annotations

import re

from app.modules.tasks_analyzer.understanding.preprocess import normalize_text

_DIACRITICS = re.compile(r"[ً-ْٰ]")       # tashkeel, incl. shadda: «صدّر» → «صدر»
_AR = "ء-يٱ-ۓ"


def _ar_words(*words: str) -> str:
    return rf"(?<![{_AR}])[وف]?(?:{'|'.join(words)})(?:لي|لى|لنا|ها|هم|ه|ي|نا)?(?![{_AR}])"


_PDF = re.compile(r"\bp\.?\s?d\.?\s?f\b|بي\s?دي\s?[اإ]ف|بى\s?دى\s?[اإ]ف", re.IGNORECASE)

_VERB = re.compile(
    r"\b(export|download|print)\b|"
    + _ar_words("صدر", "تصدير", "نزل", "تنزيل", "حمل", "تحميل", "اطبع", "إطبع", "طباعة"),
    re.IGNORECASE)

_REFERENCE = re.compile(
    r"\b(report|summary|it|this|that|these|those|them|everything|all|conversation|chat|session|answers?|results?|"
    r"questions?|analytics|analysis|file|document)\b|"
    + _ar_words("تقرير", "التقرير", "ملخص", "الملخص", "ده", "دي", "دول", "هذا", "هذه", "ذلك", "كل", "الكل",
                "المحادثة", "الشات", "النتائج", "الإجابات", "الاجابات", "الأسئلة", "الاسئلة", "التحليل",
                "التحليلات", "ملف"),
    re.IGNORECASE)


def is_export_request(text: str) -> bool:
    clean = _DIACRITICS.sub("", normalize_text(text or ""))
    if not clean:
        return False
    if _PDF.search(clean):
        return True
    return bool(_VERB.search(clean) and _REFERENCE.search(clean))
