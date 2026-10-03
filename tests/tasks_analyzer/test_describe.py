from __future__ import annotations

from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.compute.describe import definitions_for, interpretation
from app.modules.tasks_analyzer.models.resolved import EntityRef, ResolvedFilter, ResolvedQuery, ResolvedWindow, Scope
from app.modules.tasks_analyzer.semantic.time_windows import resolve_period
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")


def scope(kind: str = "all") -> Scope:
    return Scope(role="EMPLOYER", kind=kind, user_id="u", employer_id="e",  # type: ignore[arg-type]
                 site_ids=None, assignee_id=None)


def rf(field: str, op: str, values: list[str] | None = None, labels: list[str] | None = None, origin: str = "llm") -> ResolvedFilter:
    values = values or []
    return ResolvedFilter(field=field, op=op, values=values, labels=labels if labels is not None else values, origin=origin)  # type: ignore[arg-type]


def rq(*filters: ResolvedFilter, **overrides) -> ResolvedQuery:
    base = dict(index=0, section=None, topic="overdue_stale", shape="list", subject="task", metrics=["task_count"],
                filters=list(filters), window=None, group_by=[], sort=None, limit=None, yes_no=False, target_task=None,
                stale_after_days=14, defaults_applied=[], caveats=[])
    base.update(overrides)
    return ResolvedQuery(**base)


def window(on: str, preset: str, **kwargs) -> ResolvedWindow:
    period = resolve_period(preset, now=FIXTURE_NOW, tz=CAIRO, week_start="sunday", **kwargs)
    return ResolvedWindow(on=on, preset=preset, start=period.start, end=period.end,
                          label_en=period.label_en, label_ar=period.label_ar)


def fs11_like(lang: str) -> ResolvedQuery:
    """'urgent tasks more than 3 days late at maadi', with the defaults the canonicalizer adds on top."""
    urgent = ["Urgent"] if lang == "en" else ["عاجلة"]
    return rq(rf("priority", "in", ["URGENT"], urgent), rf("days_overdue", "gt", ["3"]), rf("is_overdue", "is_true"),
              rf("site", "in", ["site-1"], ["maadi"]),
              rf("status_category", "in", ["open"], origin="default"), rf("is_draft", "is_false", origin="default"))


def test_interpretation_en_ar():
    assert interpretation(fs11_like("en"), scope(), "en") == "All tasks, overdue, urgent, more than 3 days overdue, at maadi."
    assert interpretation(fs11_like("ar"), scope(), "ar") == "جميع المهام، المتأخرة، العاجلة، المتأخرة بأكثر من 3 أيام، في maadi"


def test_definitions_used():
    status = rq(shape="breakdown", topic="status_progress", group_by=["status"], metrics=["task_count", "overdue_count"])
    assert "exact_statuses" in definitions_for(status)
    stale = rq(rf("is_stale", "is_true"), stale_after_days=14)
    assert "stale_14d" in definitions_for(stale)
    assert "stale_7d" in definitions_for(rq(rf("is_stale", "is_true"), stale_after_days=7))


# ---- extras (not in the P07 test table) ----


def en(q: ResolvedQuery, kind: str = "all") -> str:
    return interpretation(q, scope(kind), "en")


def test_scope_part():
    assert en(rq(topic="status_progress")) == "All tasks."
    assert en(rq(topic="status_progress"), "sites") == "Tasks at your sites."
    assert en(rq(topic="status_progress"), "own") == "Your tasks."
    assert interpretation(rq(), scope("own"), "ar") == "مهامك"
    assert interpretation(rq(), scope("sites"), "ar") == "المهام في مواقعك"
    assert en(rq(subject="subtask")) == "All subtasks." and en(rq(subject="subtask"), "own") == "Your subtasks."
    assert interpretation(rq(subject="subtask"), scope(), "ar") == "جميع المهام الفرعية"


def test_status_and_category_part():
    assert en(rq(rf("status_category", "in", ["open"], ["Open"]))) == "All tasks, open."
    assert en(rq(rf("status", "in", ["ON_HOLD", "NOT_STARTED"], ["On hold", "Not started"]))) == "All tasks, on hold or not started."
    assert en(rq(rf("status", "not_in", ["COMPLETED"], ["Completed"]))) == "All tasks, not completed."
    assert interpretation(rq(rf("status", "in", ["ON_HOLD"], ["معلقة"])), scope(), "ar") == "جميع المهام، المعلقة"
    assert interpretation(rq(rf("status", "in", ["IN_PROGRESS"], ["قيد التنفيذ"])), scope(), "ar") == "جميع المهام، قيد التنفيذ"
    assert interpretation(rq(rf("status", "not_in", ["COMPLETED"], ["مكتملة"])), scope(), "ar") == "جميع المهام، غير المكتملة"
    assert en(rq(rf("subtask_status", "in", ["DONE"], ["Done"]), subject="subtask")) == "All subtasks, done."


def test_flag_part():
    assert en(rq(rf("is_due_soon", "is_true"))) == "All tasks, due soon."
    assert en(rq(rf("is_late_start", "is_true"))) == "All tasks, not started on time."
    assert en(rq(rf("is_overdue", "is_false"))) == "All tasks, not overdue."
    assert en(rq(rf("is_stale", "is_true"))) == "All tasks, stale (14+ days without activity or status change)."
    assert en(rq(rf("is_stale", "is_true"), stale_after_days=7)) == "All tasks, stale (7+ days without activity or status change)."
    assert interpretation(rq(rf("is_stale", "is_true")), scope(), "ar") == "جميع المهام، الراكدة (14 يومًا أو أكثر بدون نشاط أو تغيير في الحالة)"
    assert en(rq(rf("is_draft", "is_true"))) == "All tasks, draft."
    assert en(rq(rf("has_subtasks", "is_true"))) == "All tasks, with subtasks."
    assert en(rq(rf("completed_late", "is_true"))) == "All tasks, completed late."
    # flags come before the priority, whatever the order of the filters
    both = rq(rf("priority", "in", ["URGENT"], ["Urgent"]), rf("is_overdue", "is_true"))
    assert en(both) == "All tasks, overdue, urgent."


def test_number_part():
    cases = [
        (rf("days_overdue", "gte", ["3"]), "3 or more days overdue"),
        (rf("days_overdue", "lt", ["3"]), "less than 3 days overdue"),
        (rf("days_overdue", "lte", ["3"]), "at most 3 days overdue"),
        (rf("days_overdue", "eq", ["3"]), "3 days overdue"),
        (rf("days_overdue", "between", ["3", "7"]), "3 to 7 days overdue"),
        (rf("due_in_days", "lte", ["2"]), "due within 2 days"),
        (rf("due_in_days", "gt", ["2"]), "due in more than 2 days"),
        (rf("idle_days", "gt", ["7"]), "without activity for more than 7 days"),
        (rf("progress_pct", "lt", ["50"]), "under 50% progress"),
        (rf("progress_pct", "gte", ["80"]), "at least 80% progress"),
        (rf("progress_pct", "between", ["20", "60"]), "20–60% progress"),
        (rf("days_in_status", "gt", ["5"]), "in the same status for more than 5 days"),
    ]
    for filter_, phrase in cases:
        assert en(rq(filter_)) == f"All tasks, {phrase}.", phrase
    assert interpretation(rq(rf("days_overdue", "gt", ["1"])), scope(), "ar") == "جميع المهام، المتأخرة بأكثر من 1 يوم"
    assert interpretation(rq(rf("progress_pct", "lt", ["50"])), scope(), "ar") == "جميع المهام، بنسبة إنجاز أقل من 50%"
    assert interpretation(rq(rf("days_in_status", "gt", ["5"])), scope(), "ar") == "جميع المهام، في نفس الحالة منذ أكثر من 5 أيام"


def test_status_is_folded_into_the_days_in_status_phrase():
    on_hold = rq(rf("status", "in", ["ON_HOLD"], ["On hold"]), rf("days_in_status", "gt", ["5"]))
    assert en(on_hold) == "All tasks, on hold for more than 5 days."  # "on hold" is not said twice
    two = rq(rf("status", "in", ["ON_HOLD", "NOT_STARTED"], ["On hold", "Not started"]), rf("days_in_status", "gt", ["5"]))
    assert en(two) == "All tasks, on hold or not started, in the same status for more than 5 days."
    assert interpretation(rq(rf("status", "in", ["ON_HOLD"], ["معلقة"]), rf("days_in_status", "gt", ["5"])), scope(), "ar") \
        == "جميع المهام، المعلقة منذ أكثر من 5 أيام"


def test_people_site_and_title_parts():
    q = rq(rf("assignee", "in", ["e1", "e2"], ["Lara Mohamed", "Sara"]), rf("lead", "in", ["e3"], ["Omar"]),
           rf("site", "in", ["s1", "s2"], ["maadi", "fayoum"]), rf("title", "contains", ["HVAC"]))
    assert en(q) == 'All tasks, assigned to Lara Mohamed or Sara, led by Omar, at maadi or fayoum, matching "HVAC".'
    assert interpretation(q, scope(), "ar") == 'جميع المهام، المسندة إلى Lara Mohamed أو Sara، بقيادة Omar، في maadi أو fayoum، التي تحتوي على "HVAC"'
    me = rq(rf("assignee", "in", ["u"], ["@me"]), rf("lead", "in", ["u"], ["@me"]))
    assert en(me) == "All tasks, assigned to you, led by you."
    assert interpretation(me, scope(), "ar") == "جميع المهام، المسندة إلى أنت، بقيادة أنت"


def test_priority_part():
    assert en(rq(rf("priority", "in", ["URGENT", "HIGH"], ["Urgent", "High"]))) == "All tasks, urgent or high."
    assert en(rq(rf("priority", "not_in", ["LOW"], ["Low"]))) == "All tasks, not low."
    assert interpretation(rq(rf("priority", "in", ["HIGH", "MEDIUM"], ["عالية", "متوسطة"])), scope(), "ar") == "جميع المهام، العالية أو المتوسطة"


def test_window_part():
    this_week = window("scheduled", "this_week")
    assert en(rq(window=this_week)) == "All tasks, scheduled this week (27 Sep – 3 Oct)."  # the weekday names are dropped
    assert interpretation(rq(window=this_week), scope(), "ar").startswith("جميع المهام، المجدولة هذا الأسبوع (27")
    assert "الأحد" not in interpretation(rq(window=this_week), scope(), "ar")
    assert en(rq(window=window("due_date", "today"))) == "All tasks, due today (3 Oct)."
    assert en(rq(window=window("start_date", "next_week"))) == "All tasks, starting next week (4 Oct – 10 Oct)."
    assert en(rq(window=window("completed_date", "this_month"))) == "All tasks, completed this month (October 2026)."
    assert en(rq(window=window("last_activity", "last_n_days", n_days=7))) == "All tasks, updated in the last 7 days."
    custom = window("due_date", "custom", from_date="2026-09-01", to_date="2026-09-30")
    assert en(rq(window=custom)) == "All tasks, due 1 Sep 2026 – 30 Sep 2026."
    assert en(rq(window=window("due_date", "next_n_days", n_days=2))) == "All tasks, due in the next 2 days."


def test_default_filters_are_not_described():
    defaults_only = rq(rf("status_category", "in", ["open"], ["Open"], origin="default"), rf("is_draft", "is_false", origin="default"),
                       rf("is_overdue", "is_true", origin="default"))
    assert en(defaults_only) == "All tasks."
    assert en(rq()) == "All tasks."


def test_detail_sentence():
    q = rq(shape="detail", target_task=EntityRef(kind="task", id="t", name="HVAC calibration"))
    assert en(q) == 'Task "HVAC calibration"'
    assert interpretation(q, scope(), "ar") == 'المهمة "HVAC calibration"'
    assert interpretation(rq(window=window("last_activity", "last_n_days", n_days=7)), scope(), "ar") == "جميع المهام، التي تم تحديثها خلال آخر 7 أيام"


def test_definitions_codes():
    assert definitions_for(rq(topic="status_progress")) == []
    assert definitions_for(rq()) == ["overdue_api_flag"]  # the overdue/stale topic is about the overdue flag
    assert definitions_for(rq(topic="status_progress", metrics=["overdue_rate"])) == ["overdue_api_flag"]
    assert definitions_for(rq(rf("days_overdue", "gt", ["3"]), topic="status_progress")) == ["overdue_api_flag"]
    assert definitions_for(rq(topic="status_progress", shape="breakdown", group_by=["overdue_bucket"])) == ["overdue_api_flag"]
    assert definitions_for(rq(topic="status_progress", metrics=["stale_count"], stale_after_days=30)) == ["stale_30d"]
    assert definitions_for(rq(rf("progress_pct", "lt", ["50"]), topic="status_progress")) == ["progress_subtasks_else_checklist"]
    assert definitions_for(rq(topic="status_progress", metrics=["avg_progress_pct"])) == ["progress_subtasks_else_checklist"]
    assert "progress_subtasks_else_checklist" in definitions_for(rq(topic="status_progress", shape="detail"))
    sched = definitions_for(rq(topic="status_progress", window=window("scheduled", "this_week")))
    assert sched == ["scheduled_overlap", "week_starts_sunday"]
    assert definitions_for(rq(topic="status_progress", window=window("due_date", "last_week"))) == ["week_starts_sunday"]
    assert definitions_for(rq(topic="status_progress", window=window("due_date", "today"))) == []
    assert definitions_for(rq(topic="status_progress", defaults_applied=["open_only", "drafts_excluded"])) == ["drafts_excluded"]
    assert definitions_for(rq(topic="status_progress", shape="breakdown", group_by=["assignee"])) == ["assignee_multi_count"]
    for completion in (dict(metrics=["completed_count"]), dict(metrics=["on_time_rate"]), dict(window=window("completed_date", "today"))):
        assert "completed_at_from_activity" in definitions_for(rq(topic="status_progress", **completion))
    assert "completed_at_from_activity" in definitions_for(rq(rf("completed_late", "is_true"), topic="status_progress"))
    everything = definitions_for(rq(rf("is_stale", "is_true"), window=window("scheduled", "this_week"), shape="breakdown",
                                    group_by=["status", "assignee"], defaults_applied=["drafts_excluded"]))
    assert everything == ["overdue_api_flag", "stale_14d", "scheduled_overlap", "week_starts_sunday", "drafts_excluded",
                          "exact_statuses", "assignee_multi_count"]  # in the documented order, each once
