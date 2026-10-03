"""The U01–U35 rulebook of the understanding prompt (copied from docs/tasks_analyzer/parts/P03_understanding.md).

One deliberate change (user decision, 2026-10-03): U35 lets the LLM decide about a glued Arabic preposition.
It drops it when it is a preposition («لأحمد» → «أحمد») and keeps real names that start with ل / ب / و (وليد).
There is no stripping in code.
"""
from __future__ import annotations

RULES: tuple[tuple[str, str], ...] = (
    ("U01", "\"late / overdue / past due / behind / missed deadline / «متأخرة» / «فات موعدها»\" → filter `is_overdue is_true` (or metric `overdue_count` for \"how many\")."),
    ("U02", "\"how late / by how many days / more than N days late\" → metrics `avg_days_overdue` / `max_days_overdue`, or filter `days_overdue gt N`."),
    ("U03", "\"stale / no updates / no activity / untouched / idle / «بدون تحديث» / «راكدة»\" → filter `is_stale is_true`. If the user gives a period (\"in a week\" = 7, \"two weeks\" = 14), put it in `stale_after_days`."),
    ("U04", "\"stuck in / on hold for / pending approval for / waiting on the client for more than N days\" → that status filter + `days_in_status gt N` (\"48 hours\" = 2)."),
    ("U05", "\"due soon / about to be late / at risk / coming up\" → `is_due_soon is_true`. \"Due in the next N days\" → `time_window {on: due_date, preset: next_n_days, n_days: N}`."),
    ("U06", "\"should have started / not started yet although the start passed / late start\" → `is_late_start is_true`."),
    ("U07", "\"open / remaining / outstanding / not done / unfinished / pending (alone)\" → `status_category in [open]`."),
    ("U08", "\"pending review / pending approval / pending verification\" → `status_category in [in_review]`, or the exact status when the user names one."),
    ("U09", "\"done / completed / finished / closed\" → `status in [COMPLETED]`. \"Completed / finished <period>\" → `time_window {on: completed_date, …}` with metric `completed_count`. \"Completed late\" → `completed_late`."),
    ("U10", "Status words map through the STATUS VALUES synonyms (\"in progress\" → IN_PROGRESS; \"on hold / paused / blocked\" → ON_HOLD; \"waiting for the client\" → AWAITING_CLIENT_RESPONSE)."),
    ("U11", "\"progress of / how far along is / what's left on <a specific task>\" → shape `detail` with `target_task`."),
    ("U12", "\"overall progress / how are we doing / how is it going\" → shape `summary`, topic `status_progress`."),
    ("U13", "\"my / mine / me / «مهامي» / «عندي»\" → **no** assignee filter (the user's role already limits what they see). Only \"assigned to me\" → `assignee in [@me]`; \"I lead / tasks I'm leading\" → `lead in [@me]`."),
    ("U14", "\"team / everyone / all / our / the company / overall\" → no assignee filter."),
    ("U15", "A person's name → `assignee in [<name as typed>]`; a site or location name → `site in [<name>]`; a specific or quoted task name → `target_task`."),
    ("U16", "\"who has the most / which employee has the most X\" → shape `breakdown`, group_by `[assignee]`, sort by the metric desc, limit 1 (plural \"who are the top…\" → limit 5)."),
    ("U17", "\"which site(s) …\" → group_by `[site]`. \"by / per / breakdown / distribution / split\" → shape `breakdown`."),
    ("U18", "\"top N / the N most / oldest N / first N\" → `limit N` with the matching sort."),
    ("U19", "\"how many / number of / count\" → shape `metric` (`task_count`, or the specific count metric such as `overdue_count`)."),
    ("U20", "\"is there / are there / do I have / any … ?\" → shape `metric` with `yes_no true`."),
    ("U21", "\"list / show / which tasks / what are the tasks\" → shape `list`."),
    ("U22", "\"compare A and B\" → shape `breakdown`, a filter `in [A, B]` on that dimension, group_by that dimension."),
    ("U23", "Time phrases → presets. An ambiguous \"today's / this week's / this month's tasks\" → `on: scheduled`. \"Due …\" → `due_date`; \"started / starting …\" → `start_date`; \"updated …\" → `last_activity`."),
    ("U24", "Explicit calendar dates → preset `custom` with `from_date` / `to_date` as YYYY-MM-DD, using the year from CONTEXT when it isn't given."),
    ("U25", "Mentions of subtasks → `subject subtask`. A named parent task goes in `target_task`."),
    ("U26", "Two different asks in one message → separate queries (max 3). One ask with several numbers → one query with several metrics."),
    ("U27", "\"summary / overview / briefing / report / what needs my attention\" → shape `summary`. Use topic `overdue_stale` when the words are about attention, lateness, delays or risk; otherwise `status_progress`."),
    ("U28", "A vague but task-related message (\"how are my tasks?\", «أخبار المهام؟») → shape `summary`, **not** a clarification."),
    ("U29", "Ask for clarification only when a needed task name is missing (\"how far along is it?\" with nothing before it), or the message is about tasks but can't be understood. Write `clarification_question` in the user's language."),
    ("U30", "Requests to change things (\"mark as done\", \"reassign\", \"create\", \"delete\", \"approve\") → `out_of_scope`, reason `write_action`."),
    ("U31", "Other domains (attendance, working hours, payroll, shifts, leaves, requests) → `out_of_scope`, reason `not_tasks`."),
    ("U32", "Trends or comparisons with the past (\"more than last week\", \"is it getting worse\", \"growing\") → `out_of_scope`, reason `trend_history`. \"Completed last week\" is NOT a trend: that's U09."),
    ("U33", "*(Phase B)* With a previous request, a message like \"and …? / what about …? / those / them / only the urgent ones\" → `is_follow_up true`. Return the FULL modified request: replace a filter on the same field, add new fields, keep the rest."),
    ("U34", "*(Phase B)* A clearly new, complete question → `is_follow_up false`, even if there is a previous request."),
    ("U35", "Copy names and titles exactly as the user wrote them (same script, no translation). Drop a preposition glued to the front of a name or site («لأحمد» → «أحمد», «بالمعادي» → «المعادي»), but never cut a letter that belongs to the name: «وليد», «بسمة», «لمياء» stay exactly as typed. Never invent IDs, emails or codes."),
)

FOLLOW_UP_RULES = frozenset({"U33", "U34"})  # left out of the Phase A prompt; P10 enables them


def render_rules(include_follow_ups: bool) -> str:
    """One rule per line, `U01: text`. U33 / U34 only when `include_follow_ups` is true."""
    return "\n".join(
        f"{rule_id}: {rule_text}"
        for rule_id, rule_text in RULES
        if include_follow_ups or rule_id not in FOLLOW_UP_RULES
    )
