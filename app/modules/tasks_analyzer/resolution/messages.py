"""Plain-text pieces of clarification messages (the sentences themselves live in app/core/i18n.py)."""
from __future__ import annotations

from typing import Sequence

from app.core.i18n import t
from app.modules.tasks_analyzer.models.resolved import EntityRef


def format_options(options: Sequence[EntityRef], lang: str) -> str:
    """Numbered plain-text lines: '1. acuanix-el higaz (101 tasks)' / '1. acuanix-el higaz (101 مهمة)'.
    The count is shown only when known."""
    lines = []
    for number, option in enumerate(options, start=1):
        line = f"{number}. {option.name}"
        if option.count is not None:
            line += f" ({t('ta.fmt.task_count', lang=lang, n=option.count)})"
        lines.append(line)
    return "\n".join(lines)


def format_suggestions(options: Sequence[EntityRef], lang: str) -> str:
    """' Did you mean: A, B?' or '' if none."""
    if not options:
        return ""
    separator = "، " if lang.lower().startswith("ar") else ", "
    return t("ta.suggest.did_you_mean", lang=lang, names=separator.join(option.name for option in options))
