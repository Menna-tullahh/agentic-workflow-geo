"""A deterministic sentence that says what a result covers, in the request language, plus the definition codes it relies on.

Default filters (origin "default") are NOT part of the sentence: P08 states them as assumptions.
"""
from __future__ import annotations

import re

from app.modules.tasks_analyzer.models.resolved import ResolvedFilter, ResolvedQuery, Scope

_WEEK_PRESETS = ("this_week", "last_week", "next_week")
_STATUS_FIELDS = ("status", "status_category", "subtask_status")
_WEEKDAYS_EN = re.compile(r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) ")
_WEEKDAYS_AR = re.compile(r"(?:الاثنين|الثلاثاء|الأربعاء|الخميس|الجمعة|السبت|الأحد) ")

_SCOPE = {
    ("all", "task"): ("All tasks", "جميع المهام"), ("sites", "task"): ("Tasks at your sites", "المهام في مواقعك"),
    ("own", "task"): ("Your tasks", "مهامك"),
    ("all", "subtask"): ("All subtasks", "جميع المهام الفرعية"),
    ("sites", "subtask"): ("Subtasks at your sites", "المهام الفرعية في مواقعك"),
    ("own", "subtask"): ("Your subtasks", "مهامك الفرعية"),
}

# field → (EN when is_true, EN when is_false, AR when is_true, AR when is_false); {days} = the stale threshold
_FLAGS = {
    "is_overdue": ("overdue", "not overdue", "المتأخرة", "غير المتأخرة"),
    "is_due_soon": ("due soon", "not due soon", "التي قرب موعدها", "التي لم يقترب موعدها"),
    "is_late_start": ("not started on time", "started on time", "التي لم تبدأ في موعدها", "التي بدأت في موعدها"),
    "is_stale": ("stale ({days}+ days without activity or status change)", "not stale",
                 "الراكدة ({days} يومًا أو أكثر بدون نشاط أو تغيير في الحالة)", "غير الراكدة"),
    "is_draft": ("draft", "not draft", "المسودة", "غير المسودة"),
    "has_subtasks": ("with subtasks", "without subtasks", "التي لها مهام فرعية", "التي ليس لها مهام فرعية"),
    "completed_late": ("completed late", "completed on time", "التي اكتملت متأخرة", "التي اكتملت في موعدها"),
}

# field → op → (EN, AR); {n} {a} {b} = the numbers; {s} = the status phrase (days_in_status only)
_NUMBERS = {
    "days_overdue": {
        "gt": ("more than {n} days overdue", "المتأخرة بأكثر من {n} {d}"),
        "gte": ("{n} or more days overdue", "المتأخرة {n} {d} أو أكثر"),
        "lt": ("less than {n} days overdue", "المتأخرة بأقل من {n} {d}"),
        "lte": ("at most {n} days overdue", "المتأخرة {n} {d} على الأكثر"),
        "eq": ("{n} days overdue", "المتأخرة {n} {d}"),
        "between": ("{a} to {b} days overdue", "المتأخرة من {a} إلى {b} أيام"),
    },
    "due_in_days": {
        "gt": ("due in more than {n} days", "تستحق بعد أكثر من {n} {d}"),
        "gte": ("due in {n} or more days", "تستحق بعد {n} {d} أو أكثر"),
        "lt": ("due in less than {n} days", "تستحق خلال أقل من {n} {d}"),
        "lte": ("due within {n} days", "تستحق خلال {n} {d}"),
        "eq": ("due in {n} days", "تستحق بعد {n} {d}"),
        "between": ("due in {a} to {b} days", "تستحق بعد {a} إلى {b} أيام"),
    },
    "idle_days": {
        "gt": ("without activity for more than {n} days", "بدون نشاط منذ أكثر من {n} {d}"),
        "gte": ("without activity for {n} or more days", "بدون نشاط منذ {n} {d} أو أكثر"),
        "lt": ("with activity in the last {n} days", "لها نشاط خلال آخر {n} {d}"),
        "lte": ("with activity within {n} days", "لها نشاط خلال {n} {d}"),
        "eq": ("without activity for {n} days", "بدون نشاط منذ {n} {d}"),
        "between": ("without activity for {a} to {b} days", "بدون نشاط منذ {a} إلى {b} أيام"),
    },
    "days_in_status": {
        "gt": ("{s} for more than {n} days", "{s} منذ أكثر من {n} {d}"),
        "gte": ("{s} for {n} or more days", "{s} منذ {n} {d} أو أكثر"),
        "lt": ("{s} for less than {n} days", "{s} منذ أقل من {n} {d}"),
        "lte": ("{s} for at most {n} days", "{s} منذ {n} {d} على الأكثر"),
        "eq": ("{s} for {n} days", "{s} منذ {n} {d}"),
        "between": ("{s} for {a} to {b} days", "{s} منذ {a} إلى {b} أيام"),
    },
    "progress_pct": {
        "lt": ("under {n}% progress", "بنسبة إنجاز أقل من {n}%"),
        "lte": ("at most {n}% progress", "بنسبة إنجاز {n}% على الأكثر"),
        "gt": ("over {n}% progress", "بنسبة إنجاز أكثر من {n}%"),
        "gte": ("at least {n}% progress", "بنسبة إنجاز {n}% على الأقل"),
        "eq": ("{n}% progress", "بنسبة إنجاز {n}%"),
        "between": ("{a}–{b}% progress", "بنسبة إنجاز من {a}% إلى {b}%"),
    },
}

_WINDOW = {  # anchor → (EN prefix, AR prefix)
    "scheduled": ("scheduled", "المجدولة"), "due_date": ("due", "التي تستحق"), "start_date": ("starting", "التي تبدأ"),
    "completed_date": ("completed", "التي اكتملت"), "last_activity": ("updated", "التي تم تحديثها"),
}


def _ar(lang: str) -> bool:
    return lang.lower().startswith("ar")


def _or(lang: str) -> str:
    return " أو " if _ar(lang) else " or "


def _names(f: ResolvedFilter, lang: str) -> str:
    shown = [("أنت" if _ar(lang) else "you") if label == "@me" else label for label in (f.labels or f.values)]
    return _or(lang).join(shown)


def _definite(label: str) -> str:
    """Arabic: «عاجلة» → «العاجلة» for a one-word adjective; longer phrases («قيد التنفيذ») stay as they are."""
    return label if " " in label else "ال" + label


def _status_phrase(f: ResolvedFilter, lang: str) -> str:
    labels = [_definite(x) if _ar(lang) else x.lower() for x in (f.labels or f.values)]
    text = _or(lang).join(labels)
    if f.op == "not_in":
        return ("غير " if _ar(lang) else "not ") + text
    return text


def _days_word_ar(n: str) -> str:
    return "يوم" if n.strip() == "1" else "أيام"


def _number_phrase(f: ResolvedFilter, lang: str, status_text: str | None) -> str | None:
    template = _NUMBERS.get(f.field, {}).get(f.op)
    if template is None or not f.values:
        return None
    a, b = f.values[0], (f.values[1] if len(f.values) > 1 else "")
    s = status_text or ("في نفس الحالة" if _ar(lang) else "in the same status")
    text = template[1 if _ar(lang) else 0]
    return text.format(n=a, a=a, b=b, s=s, d=_days_word_ar(a))


def _strip_weekdays(label: str, lang: str) -> str:
    return (_WEEKDAYS_AR if _ar(lang) else _WEEKDAYS_EN).sub("", label)


def interpretation(q: ResolvedQuery, scope: Scope, lang: str) -> str:
    ar = _ar(lang)
    if q.shape == "detail" and q.target_task is not None:
        return f"المهمة \"{q.target_task.name}\"" if ar else f"Task \"{q.target_task.name}\""

    filters = [f for f in q.filters if f.origin == "llm"]
    parts: list[str] = []
    english, arabic = _SCOPE.get((scope.kind, q.subject), _SCOPE[("all", "task")])
    parts.append(arabic if ar else english)

    days_in_status = next((f for f in filters if f.field == "days_in_status"), None)
    status_filters = [f for f in filters if f.field in _STATUS_FIELDS]
    folded_status: str | None = None  # a single status that the "… for more than N days" phrase already names
    if days_in_status is not None and len(status_filters) == 1 and status_filters[0].op == "in" \
            and len(status_filters[0].values) == 1:
        folded_status = _status_phrase(status_filters[0], lang)
        status_filters = []
    parts += [_status_phrase(f, lang) for f in status_filters]

    for f in filters:  # flags come before the priority (the spec's examples)
        flag = _FLAGS.get(f.field)
        if flag is not None and f.op in ("is_true", "is_false"):
            text = flag[(2 if ar else 0) + (0 if f.op == "is_true" else 1)]
            parts.append(text.format(days=q.stale_after_days))

    for f in filters:
        if f.field == "priority":
            labels = [_definite(x) if ar else x.lower() for x in (f.labels or f.values)]
            text = _or(lang).join(labels)
            parts.append((("غير " if ar else "not ") + text) if f.op == "not_in" else text)

    for f in filters:
        if f.field in _NUMBERS:
            phrase = _number_phrase(f, lang, folded_status if f.field == "days_in_status" else None)
            if phrase:
                parts.append(phrase)

    for f in filters:
        if f.field == "assignee":
            parts.append(("المسندة إلى " if ar else "assigned to ") + _names(f, lang))
    for f in filters:
        if f.field == "lead":
            parts.append(("بقيادة " if ar else "led by ") + _names(f, lang))
    for f in filters:
        if f.field == "site":
            parts.append(("في " if ar else "at ") + _names(f, lang))
    for f in filters:
        if f.field == "title" and f.values:
            parts.append(f"التي تحتوي على \"{f.values[0]}\"" if ar else f"matching \"{f.values[0]}\"")

    if q.window is not None:
        prefix = _WINDOW.get(q.window.on, ("", ""))[1 if ar else 0]
        label = _strip_weekdays(q.window.label_ar if ar else q.window.label_en, lang)
        if not ar and label.startswith("the "):  # a rolling window: "due in the next 2 days"
            prefix += " in"
        if ar and label.startswith("آخر"):  # «آخر 7 أيام» → «خلال آخر 7 أيام»
            prefix += " خلال"
        parts.append(f"{prefix} {label}".strip())

    joined = ("، " if ar else ", ").join(parts)
    return joined if ar else joined + "."


def definitions_for(q: ResolvedQuery) -> list[str]:
    """Codes of the definitions this query relies on (P08 turns them into sentences)."""
    fields = {f.field for f in q.filters}
    metrics = set(q.metrics)
    codes: list[str] = []

    def add(code: str, condition: bool) -> None:
        if condition and code not in codes:
            codes.append(code)

    add("overdue_api_flag", q.topic == "overdue_stale" or bool(fields & {"is_overdue", "days_overdue"})
        or bool(metrics & {"overdue_count", "overdue_rate", "avg_days_overdue", "max_days_overdue"})
        or "overdue_bucket" in q.group_by)
    add(f"stale_{q.stale_after_days}d", "is_stale" in fields or "stale_count" in metrics)
    add("progress_subtasks_else_checklist", "progress_pct" in fields or "avg_progress_pct" in metrics
        or q.shape == "detail")
    add("scheduled_overlap", q.window is not None and q.window.on == "scheduled")
    add("week_starts_sunday", q.window is not None and q.window.preset in _WEEK_PRESETS)
    add("drafts_excluded", "drafts_excluded" in q.defaults_applied)
    add("exact_statuses", "status" in q.group_by)
    add("completed_at_from_activity",
        bool(metrics & {"completed_count", "completed_late_count", "on_time_rate"}) or "completed_late" in fields
        or (q.window is not None and q.window.on == "completed_date"))
    add("assignee_multi_count", "assignee" in q.group_by)
    return codes
