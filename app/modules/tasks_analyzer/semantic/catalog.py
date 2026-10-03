"""The vocabulary of the tasks analyzer: the ONLY place where names, synonyms and descriptions live.

The LLM (P03) is given these names; P04, P05 and P07 execute them. Pure data, no I/O.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .statuses import (
    ASSIGNMENT_TYPES,
    CATEGORY_VALUES,
    PRIORITIES,
    STORED_STATUSES,
    SUBTASK_STATUSES,
)

FieldType = Literal["enum", "entity", "text", "bool", "number"]
Subject = Literal["task", "subtask", "both"]
Source = Literal["api", "derived", "enriched"]

OPS_BY_TYPE: dict[str, tuple[str, ...]] = {
    "enum": ("in", "not_in"), "entity": ("in",), "text": ("contains",),
    "bool": ("is_true", "is_false"), "number": ("gt", "gte", "lt", "lte", "between", "eq"),
}


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: FieldType
    subject: Subject
    source: Source
    description: str
    synonyms_en: tuple[str, ...] = ()
    synonyms_ar: tuple[str, ...] = ()
    values: tuple[str, ...] = ()          # enums only
    allows_me: bool = False               # "@me" allowed (assignee, lead)

    @property
    def ops(self) -> tuple[str, ...]:
        return OPS_BY_TYPE[self.type]


@dataclass(frozen=True)
class MetricSpec:
    name: str
    unit: Literal["count", "pct", "days"]
    subject: Subject
    description: str
    needs_activity: bool = False          # requires activity-log enrichment (P06)
    synonyms_en: tuple[str, ...] = ()
    synonyms_ar: tuple[str, ...] = ()


@dataclass(frozen=True)
class DimensionSpec:
    name: str
    subject: Subject
    description: str
    synonyms_en: tuple[str, ...] = ()
    synonyms_ar: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValueSpec:          # one enum value with display labels and synonyms
    value: str
    label_en: str
    label_ar: str
    synonyms_en: tuple[str, ...] = ()
    synonyms_ar: tuple[str, ...] = ()


def _field(name, type_, subject, source, description, en=(), ar=(), values=(), allows_me=False) -> FieldSpec:
    return FieldSpec(name, type_, subject, source, description, tuple(en), tuple(ar), tuple(values), allows_me)


def _metric(name, unit, subject, description, en=(), ar=(), needs_activity=False) -> MetricSpec:
    return MetricSpec(name, unit, subject, description, needs_activity, tuple(en), tuple(ar))


def _dimension(name, subject, description, en=(), ar=()) -> DimensionSpec:
    return DimensionSpec(name, subject, description, tuple(en), tuple(ar))


def _value(value, label_en, label_ar, en=(), ar=()) -> ValueSpec:
    return ValueSpec(value, label_en, label_ar, tuple(en), tuple(ar))


# --------------------------------------------------------------------------- FIELDS

FIELDS: dict[str, FieldSpec] = {f.name: f for f in (
    _field("status", "enum", "task", "api", "Exact task status.",
           ("status", "state"), ("حالة",), STORED_STATUSES),
    _field("status_category", "enum", "task", "derived",
           "Status group; open = every status except COMPLETED.",
           ("open", "remaining", "outstanding", "unfinished", "not done", "pending (alone)", "in review"),
           ("مفتوحة", "متبقية", "غير منتهية", "لم تكتمل", "قيد المراجعة"), CATEGORY_VALUES),
    _field("priority", "enum", "task", "api", "Task priority.",
           ("priority", "urgent", "critical", "high", "important", "medium", "normal", "low"),
           ("أولوية", "عاجلة", "طارئة", "عالية", "مهمة", "متوسطة", "منخفضة"), PRIORITIES),
    _field("site", "entity", "task", "api", "Work site / location / branch.",
           ("site", "location", "branch", "at <name>", "in <name>"), ("موقع", "فرع", "في <اسم>")),
    _field("assignee", "entity", "both", "api", "Employee assigned to the task (or subtask).",
           ("assigned to", "<name>'s tasks", "for <name>", "mine"),
           ("مسندة إلى", "مهام <اسم>", "الخاصة بـ"), allows_me=True),
    _field("lead", "entity", "task", "api", "Lead of a team task.",
           ("lead", "led by", "I lead"), ("قائد", "يقودها", "مسؤول الفريق"), allows_me=True),
    _field("title", "text", "both", "api", "Words that appear in the task title.",
           ("called", "titled", "named", "about"), ("بعنوان", "اسمها", "عن")),
    _field("assignment_type", "enum", "task", "api", "Individual or team task.",
           ("individual", "single", "team", "group"), ("فردية", "جماعية", "فريق"), ASSIGNMENT_TYPES),
    # tasks: the API flag; subtasks: derived (due < now and status != DONE). One `source` value only: "api".
    _field("is_overdue", "bool", "both", "api", "Past due and not finished.",
           ("overdue", "late", "past due", "behind", "missed deadline"),
           ("متأخرة", "فات موعدها", "متجاوزة الموعد")),
    _field("is_due_soon", "bool", "task", "derived", "Due soon (next 48 hours by default).",
           ("due soon", "about to be due", "at risk", "coming up"), ("قرب موعدها", "على وشك الاستحقاق")),
    _field("is_late_start", "bool", "task", "derived", "Not started although its start time has passed.",
           ("should have started", "late start", "not started yet"), ("لم تبدأ رغم حلول موعدها",)),
    _field("is_stale", "bool", "task", "enriched",
           "Open with no human activity, or no status change, for N days (default 14).",
           ("stale", "no updates", "no activity", "untouched", "stuck", "idle"),
           ("راكدة", "بدون تحديث", "بدون نشاط", "متوقفة منذ مدة")),
    _field("is_draft", "bool", "task", "api", "Saved as a draft (excluded unless asked).",
           ("draft",), ("مسودة",)),
    _field("has_subtasks", "bool", "task", "api", "Has at least one subtask.",
           ("with subtasks",), ("لها مهام فرعية",)),
    _field("completed_late", "bool", "task", "enriched", "Completed after its due time.",
           ("completed late", "finished late", "done late"), ("اكتملت متأخرة", "خلصت بعد موعدها")),
    _field("days_overdue", "number", "both", "derived", "Days past the due date.",
           ("days late", "overdue by", "more than N days late"), ("متأخرة بأكثر من … أيام",)),
    _field("due_in_days", "number", "task", "derived", "Days until the due date.",
           ("due in N days", "due within"), ("تستحق خلال … أيام",)),
    _field("idle_days", "number", "task", "enriched", "Days since the last human activity.",
           ("not updated for N days", "idle for"), ("بدون تحديث منذ … أيام",)),
    _field("days_in_status", "number", "task", "enriched", "Days in the current status.",
           ("for N days", "stuck for", "on hold for"), ("منذ … أيام في نفس الحالة",)),
    _field("progress_pct", "number", "task", "derived", "Progress percentage (subtasks, else checklist).",
           ("% done", "progress", "half done", "almost done"), ("نسبة الإنجاز", "نصف منجزة")),
    _field("subtask_status", "enum", "subtask", "api", "Status of a subtask.",
           ("subtask status", "subtask done/open"), ("حالة المهمة الفرعية",), SUBTASK_STATUSES),
)}

# --------------------------------------------------------------------------- METRICS

METRICS: dict[str, MetricSpec] = {m.name: m for m in (
    _metric("task_count", "count", "both", "Number of tasks (or subtasks).",
            ("how many", "number of", "count"), ("كم", "عدد")),
    _metric("share_pct", "pct", "both", "Each group's share of the total.",
            ("share", "percentage of", "distribution"), ("نسبة", "توزيع")),
    _metric("open_count", "count", "task", "Tasks not completed.",
            ("open", "remaining"), ("المفتوحة", "المتبقية")),
    _metric("completion_rate", "pct", "task", "Completed ÷ all tasks × 100.",
            ("completion rate", "% completed", "% done"), ("نسبة الإنجاز", "نسبة الإكمال")),
    _metric("overdue_count", "count", "both", "Overdue tasks.",
            ("how many overdue/late",), ("عدد المتأخرة",)),
    _metric("overdue_rate", "pct", "task", "Overdue ÷ open × 100.",
            ("share overdue", "% late"), ("نسبة المتأخرة",)),
    _metric("avg_days_overdue", "days", "task", "Average days overdue (overdue tasks).",
            ("how late on average",), ("متوسط أيام التأخير",)),
    _metric("max_days_overdue", "days", "task", "Longest delay.",
            ("most late", "oldest overdue"), ("أطول تأخير",)),
    _metric("avg_progress_pct", "pct", "task", "Average progress % (tasks with known progress).",
            ("average progress", "overall progress"), ("متوسط نسبة الإنجاز",)),
    _metric("subtask_completion_rate", "pct", "task",
            "Done subtasks ÷ all subtasks × 100 (from card counts).",
            ("subtasks done %",), ("نسبة إنجاز المهام الفرعية",)),
    _metric("due_soon_count", "count", "task", "Open tasks due soon.",
            ("due soon",), ("التي قرب موعدها",)),
    _metric("late_start_count", "count", "task", "Not-started tasks past their start.",
            ("late starts",), ("التي لم تبدأ في موعدها",)),
    _metric("stale_count", "count", "task", "Stale tasks.",
            ("stale", "no updates"), ("الراكدة",), needs_activity=True),
    _metric("avg_idle_days", "days", "task", "Average days since last activity.",
            (), ("متوسط أيام عدم التحديث",), needs_activity=True),
    _metric("max_idle_days", "days", "task", "Longest time without activity.",
            (), ("أطول مدة بدون تحديث",), needs_activity=True),
    _metric("avg_days_in_status", "days", "task", "Average days in the current status.",
            (), ("متوسط المدة في الحالة الحالية",), needs_activity=True),
    # Needs the activity log only together with a `completed_date` window; P05 (rule R6) decides that case,
    # so the flag stays False here.
    _metric("completed_count", "count", "task", "Completed tasks (in the period, if given).",
            ("completed", "finished", "done"), ("المكتملة", "اللي خلصت")),
    _metric("completed_late_count", "count", "task", "Completed after the due time.",
            ("completed late",), ("اكتملت متأخرة",), needs_activity=True),
    _metric("on_time_rate", "pct", "task", "(completed − late) ÷ completed × 100.",
            ("on-time rate",), ("نسبة الإنجاز في الموعد",), needs_activity=True),
)}

# --------------------------------------------------------------------------- DIMENSIONS

DIMENSIONS: dict[str, DimensionSpec] = {d.name: d for d in (
    _dimension("status", "task", "Exact status.", ("by status", "per status"), ("حسب الحالة",)),
    _dimension("status_category", "task", "Status group.", ("by stage", "by group"), ("حسب المرحلة",)),
    _dimension("priority", "task", "Priority.", ("by priority",), ("حسب الأولوية",)),
    _dimension("site", "task", "Site.", ("by site", "per site", "which site"), ("حسب الموقع", "أي موقع")),
    _dimension("assignee", "both", "Employee; multi-assignee tasks count under each assignee.",
               ("by employee", "per person", "who"), ("حسب الموظف", "مين")),
    _dimension("assignment_type", "task", "Individual vs team.", ("team vs individual",), ("فردية مقابل جماعية",)),
    _dimension("overdue_bucket", "task", "Delay bands: 0-1d, 2-3d, 4-7d, >7d.",
               ("by how late",), ("حسب مدة التأخير",)),
    _dimension("due_date", "task", "Due day (local YYYY-MM-DD).", ("by due date", "per day"), ("حسب تاريخ الاستحقاق",)),
    _dimension("subtask_status", "subtask", "Subtask status.", (), ("حسب حالة المهمة الفرعية",)),
    _dimension("parent_task", "subtask", "The task a subtask belongs to.", ("per task",), ("حسب المهمة",)),
)}

# --------------------------------------------------------------------------- VALUE LABELS AND SYNONYMS

STATUS_VALUES: dict[str, ValueSpec] = {v.value: v for v in (
    _value("NOT_STARTED", "Not started", "لم تبدأ",
           ("not started", "to do", "todo", "new", "not begun"), ("لم تبدأ", "جديدة", "لم يبدأ العمل")),
    _value("IN_PROGRESS", "In progress", "قيد التنفيذ",
           ("in progress", "ongoing", "working on", "started", "active"), ("قيد التنفيذ", "جارية", "شغالة")),
    _value("ON_HOLD", "On hold", "معلقة",
           ("on hold", "paused", "blocked", "suspended"), ("معلقة", "متوقفة", "موقوفة")),
    _value("AWAITING_CLIENT_RESPONSE", "Awaiting client response", "بانتظار رد العميل",
           ("waiting for client", "awaiting client", "client confirmation"), ("بانتظار العميل", "بانتظار رد العميل")),
    _value("DONE_PENDING", "Done, pending close", "منجزة بانتظار الإغلاق",
           ("done pending", "finished pending"), ("منجزة بانتظار الإغلاق",)),
    _value("PENDING_VERIFICATION", "Pending verification", "بانتظار التحقق",
           ("pending verification", "being verified", "proof review"), ("بانتظار التحقق", "قيد التحقق")),
    _value("PENDING_APPROVAL", "Pending approval", "بانتظار الموافقة",
           ("pending approval", "awaiting approval", "waiting for approval"), ("بانتظار الموافقة", "بانتظار الاعتماد")),
    _value("COMPLETED", "Completed", "مكتملة",
           ("completed", "done", "finished", "closed"), ("مكتملة", "منتهية", "خلصت", "تمت")),
)}

CATEGORY_LABELS: dict[str, ValueSpec] = {v.value: v for v in (
    _value("not_started", "Not started", "لم تبدأ"),
    _value("active", "Active", "جارية"),
    _value("paused", "Paused", "معلقة"),
    _value("waiting_client", "Waiting for client", "بانتظار العميل"),
    _value("in_review", "In review", "قيد المراجعة"),
    _value("done", "Done", "مكتملة"),
    _value("open", "Open", "مفتوحة"),
)}

PRIORITY_VALUES: dict[str, ValueSpec] = {v.value: v for v in (
    _value("URGENT", "Urgent", "عاجلة", ("urgent", "critical", "asap"), ("عاجل", "طارئ")),
    _value("HIGH", "High", "عالية", ("high", "important"), ("عالية", "مهمة")),
    _value("MEDIUM", "Medium", "متوسطة", ("medium", "normal"), ("متوسطة", "عادية")),
    _value("LOW", "Low", "منخفضة", ("low",), ("منخفضة",)),
)}

SUBTASK_STATUS_VALUES: dict[str, ValueSpec] = {v.value: v for v in (
    _value("NOT_STARTED", "Not started", "لم تبدأ"),
    _value("IN_PROGRESS", "In progress", "قيد التنفيذ"),
    _value("ON_HOLD", "On hold", "معلقة"),
    _value("DONE", "Done", "منجزة"),
)}

ASSIGNMENT_TYPE_VALUES: dict[str, ValueSpec] = {v.value: v for v in (
    _value("INDIVIDUAL", "Individual", "فردية", ("individual", "single"), ("فردية",)),
    _value("TEAM", "Team", "جماعية", ("team", "group"), ("جماعية", "فريق")),
)}

# --------------------------------------------------------------------------- TIME PRESETS AND ANCHORS

# value = preset name; label_ar and synonyms_ar come from the AR column of the spec table.
TIME_PRESETS: dict[str, ValueSpec] = {v.value: v for v in (
    _value("today", "Today", "اليوم", (), ("اليوم",)),
    _value("yesterday", "Yesterday", "أمس", (), ("أمس", "امبارح")),
    _value("tomorrow", "Tomorrow", "غدًا", (), ("غدًا", "بكرة")),
    _value("this_week", "This week", "هذا الأسبوع", (), ("هذا الأسبوع", "الأسبوع ده")),
    _value("last_week", "Last week", "الأسبوع الماضي", (), ("الأسبوع الماضي", "اللي فات")),
    _value("next_week", "Next week", "الأسبوع القادم", (), ("الأسبوع القادم", "الجاي")),
    _value("this_month", "This month", "هذا الشهر", (), ("هذا الشهر",)),
    _value("last_month", "Last month", "الشهر الماضي", (), ("الشهر الماضي",)),
    _value("next_month", "Next month", "الشهر القادم", (), ("الشهر القادم",)),
    _value("last_n_days", "Last N days", "آخر N أيام", (), ("آخر N أيام",)),
    _value("next_n_days", "Next N days", "خلال الـ N أيام القادمة", (), ("خلال الـ N أيام القادمة",)),
    _value("before_today", "Before today", "قبل اليوم", (), ("قبل اليوم",)),
    _value("custom", "Custom dates", "من … إلى …", (), ("من … إلى …",)),
)}

# The "meaning (prompt text)" column. ValueSpec has no description field, so it lives here.
TIME_PRESET_MEANINGS: dict[str, str] = {
    "today": "that calendar day",
    "yesterday": "that calendar day",
    "tomorrow": "that calendar day",
    "this_week": "calendar week, starting Sunday",
    "last_week": "calendar week, starting Sunday",
    "next_week": "calendar week, starting Sunday",
    "this_month": "calendar month",
    "last_month": "calendar month",
    "next_month": "calendar month",
    "last_n_days": "the last N×24 h until now (needs n_days)",
    "next_n_days": "from now for the next N×24 h (needs n_days)",
    "before_today": "anything before today",
    "custom": "explicit dates, inclusive (needs from_date and/or to_date)",
}

# synonyms_en / synonyms_ar hold the "when to use" cues. The Arabic labels below are not in the spec table.
TIME_ANCHORS: dict[str, ValueSpec] = {v.value: v for v in (
    _value("scheduled", "Scheduled", "مجدولة",
           ("today's tasks", "this week's tasks"), ("مهام اليوم", "مهام الأسبوع")),
    _value("due_date", "Due date", "تاريخ الاستحقاق", ("due", "deadline"), ("تستحق", "موعد التسليم")),
    _value("start_date", "Start date", "تاريخ البدء", ("start", "starting"), ("تبدأ",)),
    _value("completed_date", "Completed date", "تاريخ الإكمال",
           ("completed", "finished", "closed"), ("اكتملت", "خلصت")),
    _value("last_activity", "Last activity", "آخر نشاط", ("updated", "touched"), ("آخر تحديث",)),
)}

TIME_ANCHOR_MEANINGS: dict[str, str] = {
    "scheduled": "the task's start→due span overlaps the period; the default for ambiguous period words",
    "due_date": "due date in the period",
    "start_date": "start date in the period",
    "completed_date": "completion time in the period",
    "last_activity": "last human activity in the period",
}

LIST_SORT_FIELDS: tuple[str, ...] = ("due_at", "start_at", "days_overdue", "due_in_days", "idle_days",
                                     "days_in_status", "progress_pct", "priority", "title", "completed_at")

# --------------------------------------------------------------------------- lookups

EnumKind = Literal["status", "category", "priority", "subtask_status", "assignment_type"]

_VALUES_BY_KIND: dict[str, dict[str, ValueSpec]] = {
    "status": STATUS_VALUES,
    "category": CATEGORY_LABELS,
    "priority": PRIORITY_VALUES,
    "subtask_status": SUBTASK_STATUS_VALUES,
    "assignment_type": ASSIGNMENT_TYPE_VALUES,
}

_SPACES = re.compile(r"[\s_\-]+")


def _norm(text: str) -> str:
    """Case/space-insensitive key: 'In_Progress', ' in  progress ' and 'in-progress' all become 'in progress'."""
    return _SPACES.sub(" ", text.strip().casefold())


def _build_index(values: dict[str, ValueSpec]) -> dict[str, str]:
    index: dict[str, str] = {}
    for code, spec in values.items():
        for text in (code, spec.label_en, spec.label_ar, *spec.synonyms_en, *spec.synonyms_ar):
            key = _norm(text)
            if index.setdefault(key, code) != code:
                raise ValueError(f"catalog conflict: {text!r} means both {index[key]} and {code}")
    return index


_INDEX: dict[str, dict[str, str]] = {kind: _build_index(values) for kind, values in _VALUES_BY_KIND.items()}


def label(kind: EnumKind, value: str, lang: str) -> str:
    """Display label of an enum value in `lang` ("ar…" → Arabic, anything else → English).
    An unknown kind or value is returned unchanged."""
    spec = _VALUES_BY_KIND.get(kind, {}).get(value)
    if spec is None:
        return value
    return spec.label_ar if lang.lower().startswith("ar") else spec.label_en


def lookup_enum_synonym(kind: str, text: str) -> str | None:
    """Case/space-insensitive: an exact code, an EN synonym or an AR synonym → code; else None.
    Used by P03 to repair near-miss values ('in progress' → IN_PROGRESS)."""
    return _INDEX.get(kind, {}).get(_norm(text))
