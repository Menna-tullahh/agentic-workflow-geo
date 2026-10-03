"""Dates, numbers and plain-text clean-up. No clock is read here: the current year is passed in."""
from __future__ import annotations

import re

MAX_TEXT_CHARS = 1500
MAX_FOLLOW_UPS = 3
MAX_FOLLOW_UP_CHARS = 80

_MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTHS_AR = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر",
              "نوفمبر", "ديسمبر")
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?")


def is_arabic(lang: str) -> bool:
    return lang.lower().startswith("ar")


def short_date(iso: str | None, lang: str, *, current_year: int | None = None, with_time: bool = False) -> str:
    """'2026-10-03T14:00' → EN '3 Oct', AR '3 أكتوبر'. The year is added only when it isn't `current_year`; the time
    only when `with_time`. Unparseable input comes back unchanged; None gives ''."""
    if not iso:
        return ""
    match = _ISO.match(iso)
    if not match:
        return iso
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if not 1 <= month <= 12:
        return iso
    months = _MONTHS_AR if is_arabic(lang) else _MONTHS_EN
    text = f"{day} {months[month - 1]}"
    if current_year is not None and year != current_year:
        text += f" {year}"
    if with_time and match.group(4) is not None:
        text += f" {match.group(4)}:{match.group(5)}"
    return text


def fmt_number(value: float | None, unit: str) -> str:
    """Counts and days without decimals when whole; percentages always with one decimal; unknown as an en dash."""
    if value is None:
        return "–"
    if unit == "pct":
        return f"{value:.1f}"
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


_BOLD = re.compile(r"(\*\*|__)")
_HEADING = re.compile(r"(^|\s)#{1,6}\s+", re.MULTILINE)
_TABLE_RULE = re.compile(r"^\s*\|?[\s:\-|]*-[\s:\-|]*\|?\s*$", re.MULTILINE)
_STAR_BULLET = re.compile(r"^(\s*)\*\s+", re.MULTILINE)
_EMPHASIS = re.compile(r"\*(\S[^*\n]*?)\*")
_BLANK_RUNS = re.compile(r"\n{3,}")


def plain_text(text: str) -> str:
    """No markdown can reach the user: bold, headings, backticks, table pipes, asterisk bullets and emphasis are
    removed; `- ` list lines are kept; blank runs collapse to one blank line; cut to 1,500 characters at a line."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _BOLD.sub("", text)
    text = text.replace("`", "")
    text = _TABLE_RULE.sub("", text) if "|" in text else text
    text = text.replace("|", " ")
    text = _HEADING.sub(r"\1", text)
    text = _STAR_BULLET.sub(r"\1", text)
    text = _EMPHASIS.sub(r"\1", text).replace("*", "")
    text = "\n".join(re.sub(r"[ \t]{2,}", " ", line).rstrip() for line in text.split("\n"))
    text = _BLANK_RUNS.sub("\n\n", text).strip()
    if len(text) > MAX_TEXT_CHARS:
        cut = text[:MAX_TEXT_CHARS]
        text = cut[: cut.rfind("\n")] if "\n" in cut else cut
        text = text.rstrip()
    return text


def clean_follow_ups(items: list[str]) -> list[str]:
    """At most 3, each trimmed and cut to 80 characters; empty ones dropped."""
    out: list[str] = []
    for item in items:
        trimmed = plain_text(item).replace("\n", " ").strip()[:MAX_FOLLOW_UP_CHARS].rstrip()
        if trimmed:
            out.append(trimmed)
        if len(out) == MAX_FOLLOW_UPS:
            break
    return out
