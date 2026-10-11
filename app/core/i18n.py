"""Very small i18n layer for user-facing strings.

We intentionally keep this minimal:
- We only translate strings the app itself produces (prompts, fallbacks, confirmations).
- LLM-generated *response_text* is handled by adding an explicit language instruction
  to the relevant prompts.

If you want full i18n (plural rules, formatting, external locale files),
replace this with Babel or a JSON/YAML catalog later.
"""

from __future__ import annotations

from typing import Any, Mapping


_STRINGS: dict[str, dict[str, str]] = {
    # --- Orchestrator / Workstyle confirmation gate ---
    "workstyle.confirmation_requested": {
        "en": (
            "It is detected that you chose to create **{proposed_type}**.\n"
            "The options are:\n"
            "- workplan: fixed hours from-to, not allowed to cross midnight.\n"
            "- shift: flexible working hours; can be at midnight.\n"
            "Reply with **workplan** or **shift** to choose, or say **confirm** to proceed."
        ),
        "ar": (
            "تم اكتشاف أنك تريد إنشاء **{proposed_type}**.\n"
            "الخيارات هي:\n"
            "- **خطة عمل (workplan):** ساعات ثابتة (من–إلى) ولا يُسمح بأن تتجاوز منتصف الليل.\n"
            "- **وردية (shift):** ساعات عمل مرنة ويمكن أن تكون عند منتصف الليل ويمكن أن تتجاوز منتصف الليل.\n"
            "اكتب **workplan** أو **shift** للاختيار، أو اكتب **confirm** للمتابعة."
        ),
    },


    # --- Knowledge assistant fallbacks ---
    "ka.no_index": {
        "en": (
            "Hi. I can help with GeoInTime tasks using the Help Center, but my Help Center index is not available yet. "
            "Please ask an admin to run the reindex endpoint, then try again."
        ),
        "ar": (
            "مرحبًا. يمكنني مساعدتك في مهام GeoInTime باستخدام مركز المساعدة، لكن فهرس مركز المساعدة غير متاح حاليًا. "
            "من فضلك اطلب من المسؤول تشغيل نقطة النهاية (reindex) ثم جرّب مرة أخرى."
        ),
    },
    "ka.parse_failed": {
        "en": (
            "I can help with GeoInTime using the Help Center, but I couldn’t format the response reliably. "
            "Please re-try your question."
        ),
        "ar": (
            "يمكنني مساعدتك في GeoInTime باستخدام مركز المساعدة، لكن لم أتمكن من تنسيق الرد بشكل موثوق. "
            "من فضلك أعد إرسال سؤالك."
        ),
    },

    # --- Workplan wizard misc ---
    "workplan.created": {
        "en": "Workplan created. You can create another one by saying 'create a workplan'.",
        "ar": "تم إنشاء **خطة عمل (workplan)**. يمكنك إنشاء واحدة أخرى بكتابة: 'create a workplan'.",
    },
    "add_office.prompt": {
        "en": (
            "Add Office (placeholder)\n"
            "When you finish adding the office externally, reply **done** (or **confirm**).\n"
            "Optional: include the office name, e.g. `done office: Cairo HQ`."
        ),
        "ar": (
            "إضافة **مكتب (office)** (نسخة تجريبية)\n"
            "عندما تنتهي من إضافة المكتب خارجيًا، اكتب **done** (أو **confirm**).\n"
            "اختياري: أضف اسم المكتب، مثل: `done office: Cairo HQ`."
        ),
    },
    "add_office.done": {
        "en": "Add Office marked as done. Returning to Workplan wizard with office **{office_name}**.",
        "ar": "تم اعتبار إضافة المكتب مكتملة. جارٍ الرجوع إلى معالج الـ Workplan مع المكتب **{office_name}**.",
    },

    # --- Tasks analyzer: understanding (P03) ---
    "ta.clarify.generic": {
        "en": (
            "I couldn't work out the task question. You can ask, for example: "
            "\"How many tasks are overdue?\", \"Status breakdown of tasks at <site>\" or "
            "\"Which tasks haven't been updated in a week?\""
        ),
        "ar": (
            "لم أفهم سؤال المهام. يمكنك مثلًا أن تسأل: \"كم مهمة متأخرة؟\" أو "
            "\"توزيع حالات المهام في موقع <اسم الموقع>\" أو \"ما المهام التي لم يتم تحديثها منذ أسبوع؟\""
        ),
    },
    "ta.clarify.which_task_missing": {
        "en": "Which task do you mean? Please tell me its name.",
        "ar": "أي مهمة تقصد؟ من فضلك اذكر اسمها.",
    },
    "ta.oos.write_action": {
        "en": "I can only report on tasks; I can't change them. You can update tasks from the Task Board.",
        "ar": "يمكنني فقط عرض معلومات المهام ولا أستطيع تعديلها. يمكنك تحديث المهام من لوحة المهام.",
    },
    "ta.oos.not_tasks": {
        "en": (
            "I can answer questions about task status, progress, and overdue or stale tasks. "
            "For other topics, please ask the assistant directly."
        ),
        "ar": (
            "يمكنني الإجابة عن أسئلة حالة المهام وتقدّمها والمهام المتأخرة أو الراكدة. "
            "للمواضيع الأخرى اسأل المساعد مباشرة."
        ),
    },
    "ta.oos.trend_history": {
        "en": (
            "I can't compare with past periods yet, because I only see tasks as they are now. "
            "I can tell you the current status, what's overdue, or what was completed in a period."
        ),
        "ar": (
            "لا يمكنني المقارنة بفترات سابقة حاليًا لأنني أرى المهام بوضعها الحالي فقط. "
            "يمكنني إخبارك بالحالة الحالية أو المهام المتأخرة أو ما اكتمل خلال فترة معينة."
        ),
    },
    "ta.oos.other": {
        "en": (
            "I can help with task status, progress, and overdue or stale tasks. "
            "Could you rephrase your question about tasks?"
        ),
        "ar": (
            "يمكنني المساعدة في حالة المهام وتقدّمها والمهام المتأخرة أو الراكدة. "
            "هل يمكنك إعادة صياغة سؤالك عن المهام؟"
        ),
    },
    "ta.error.llm_unavailable": {
        "en": "Task analytics isn't available right now (the language service isn't configured).",
        "ar": "تحليلات المهام غير متاحة حاليًا (خدمة اللغة غير مهيأة).",
    },

    # --- Tasks analyzer: resolution (P04) ---
    "ta.limit.role_no_access": {
        "en": "Task analytics isn't available for your role.",
        "ar": "تحليلات المهام غير متاحة لدورك.",
    },
    "ta.limit.own_tasks_only": {
        "en": "I can only show your own tasks, so I can't report on other employees.",
        "ar": "يمكنني عرض مهامك أنت فقط، لذلك لا أستطيع عرض بيانات موظفين آخرين.",
    },
    "ta.limit.no_team_view": {
        "en": "I can only show your own tasks, so I can't compare employees.",
        "ar": "يمكنني عرض مهامك أنت فقط، لذلك لا أستطيع المقارنة بين الموظفين.",
    },
    "ta.limit.site_not_in_scope": {
        "en": "\"{name}\" isn't one of your sites, so I can't show its tasks.",
        "ar": "\"{name}\" ليس من مواقعك، لذلك لا أستطيع عرض مهامه.",
    },
    "ta.clarify.which_site": {
        "en": (
            "I found more than one site matching \"{name}\". Which one do you mean?\n{options}\n"
            "Please reply with the full site name."
        ),
        "ar": "وجدت أكثر من موقع يطابق \"{name}\". أيّها تقصد؟\n{options}\nمن فضلك اكتب اسم الموقع كاملًا.",
    },
    "ta.clarify.site_not_found": {
        "en": "I couldn't find a site called \"{name}\".{suggestions}",
        "ar": "لم أجد موقعًا باسم \"{name}\".{suggestions}",
    },
    "ta.clarify.which_employee": {
        "en": (
            "I found more than one employee matching \"{name}\". Who do you mean?\n{options}\n"
            "Please reply with the full name."
        ),
        "ar": "وجدت أكثر من موظف يطابق \"{name}\". من تقصد؟\n{options}\nمن فضلك اكتب الاسم كاملًا.",
    },
    "ta.clarify.employee_not_found": {
        "en": "I couldn't find an employee called \"{name}\".{suggestions}",
        "ar": "لم أجد موظفًا باسم \"{name}\".{suggestions}",
    },
    "ta.clarify.which_task": {
        "en": (
            "I found more than one task matching \"{name}\". Which one do you mean?\n{options}\n"
            "Please reply with the full task name."
        ),
        "ar": "وجدت أكثر من مهمة تطابق \"{name}\". أيّها تقصد؟\n{options}\nمن فضلك اكتب اسم المهمة كاملًا.",
    },
    "ta.clarify.task_not_found": {
        "en": "I couldn't find a task called \"{name}\".",
        "ar": "لم أجد مهمة باسم \"{name}\".",
    },
    "ta.suggest.did_you_mean": {
        "en": " Did you mean: {names}?",
        "ar": " هل تقصد: {names}؟",
    },
    # Not in the spec table: the "N tasks" wording used by format_options.
    "ta.fmt.task_count": {
        "en": "{n} tasks",
        "ar": "{n} مهمة",
    },

    # --- Tasks analyzer: answering (P08), copied from docs/tasks_analyzer/parts/P08_answering.md ---
    "ta.metric.task_count": {"en": "Tasks", "ar": "عدد المهام"},
    "ta.metric.share_pct": {"en": "Share", "ar": "النسبة"},
    "ta.metric.open_count": {"en": "Open", "ar": "المفتوحة"},
    "ta.metric.completion_rate": {"en": "Completion rate", "ar": "نسبة الإنجاز"},
    "ta.metric.overdue_count": {"en": "Overdue", "ar": "المتأخرة"},
    "ta.metric.overdue_rate": {"en": "Overdue rate", "ar": "نسبة المتأخرة"},
    "ta.metric.avg_days_overdue": {"en": "Average days overdue", "ar": "متوسط أيام التأخير"},
    "ta.metric.max_days_overdue": {"en": "Longest delay", "ar": "أطول تأخير"},
    "ta.metric.avg_progress_pct": {"en": "Average progress", "ar": "متوسط نسبة الإنجاز"},
    "ta.metric.subtask_completion_rate": {"en": "Subtasks done", "ar": "نسبة إنجاز المهام الفرعية"},
    "ta.metric.due_soon_count": {"en": "Due soon", "ar": "قرب موعدها"},
    "ta.metric.late_start_count": {"en": "Late starts", "ar": "لم تبدأ في موعدها"},
    "ta.metric.stale_count": {"en": "Stale", "ar": "الراكدة"},
    "ta.metric.avg_idle_days": {"en": "Average days without activity", "ar": "متوسط أيام عدم النشاط"},
    "ta.metric.max_idle_days": {"en": "Longest time without activity", "ar": "أطول مدة دون نشاط"},
    "ta.metric.avg_days_in_status": {"en": "Average days in current status", "ar": "متوسط الأيام في الحالة الحالية"},
    "ta.metric.completed_count": {"en": "Completed", "ar": "المكتملة"},
    "ta.metric.completed_late_count": {"en": "Completed late", "ar": "المكتملة متأخرة"},
    "ta.metric.on_time_rate": {"en": "On-time rate", "ar": "نسبة الإنجاز في الموعد"},
    "ta.dim.status": {"en": "status", "ar": "الحالة"},
    "ta.dim.status_category": {"en": "stage", "ar": "المرحلة"},
    "ta.dim.priority": {"en": "priority", "ar": "الأولوية"},
    "ta.dim.site": {"en": "site", "ar": "الموقع"},
    "ta.dim.assignee": {"en": "employee", "ar": "الموظف"},
    "ta.dim.assignment_type": {"en": "assignment type", "ar": "نوع الإسناد"},
    "ta.dim.overdue_bucket": {"en": "delay", "ar": "مدة التأخير"},
    "ta.dim.due_date": {"en": "due date", "ar": "تاريخ الاستحقاق"},
    "ta.dim.subtask_status": {"en": "subtask status", "ar": "حالة المهمة الفرعية"},
    "ta.dim.parent_task": {"en": "task", "ar": "المهمة"},
    "ta.tpl.yes": {"en": "Yes.", "ar": "نعم."},
    "ta.tpl.no": {"en": "No.", "ar": "لا."},
    "ta.tpl.list_header": {"en": "{n} tasks: {interpretation}", "ar": "{n} مهمة: {interpretation}"},
    "ta.tpl.breakdown_header": {"en": "{interpretation}, by {dimension}:", "ar": "{interpretation}، حسب {dimension}:"},
    "ta.tpl.and_more": {"en": "…and {n} more.", "ar": "…و{n} أخرى."},
    "ta.tpl.overdue_inline": {"en": "overdue", "ar": "متأخرة"},
    "ta.tpl.due": {"en": "due", "ar": "تستحق"},
    "ta.tpl.days_overdue": {"en": "days overdue", "ar": "أيام تأخير"},
    "ta.tpl.idle": {"en": "no activity for", "ar": "بدون نشاط منذ"},
    "ta.tpl.days": {"en": "days", "ar": "يوم"},
    "ta.tpl.at": {"en": "at", "ar": "في"},
    "ta.tpl.section.status": {"en": "By status", "ar": "حسب الحالة"},
    "ta.tpl.section.headline": {"en": "Overview", "ar": "نظرة عامة"},
    "ta.tpl.section.today": {"en": "Scheduled today", "ar": "المجدولة اليوم"},
    "ta.tpl.section.in_review": {"en": "In review", "ar": "قيد المراجعة"},
    "ta.tpl.section.by_priority": {"en": "Overdue by priority", "ar": "المتأخرة حسب الأولوية"},
    "ta.tpl.section.oldest": {"en": "Most overdue", "ar": "الأكثر تأخيرًا"},
    "ta.tpl.section.due_soon": {"en": "Due soon", "ar": "قرب موعدها"},
    "ta.tpl.section.stale": {"en": "Stale", "ar": "الراكدة"},
    "ta.empty.no_tasks": {"en": "I didn't find any tasks matching: {interpretation}.", "ar": "لم أجد أي مهام مطابقة: {interpretation}."},
    "ta.assume.open_only": {"en": "I looked at open (not completed) tasks.", "ar": "اعتمدت على المهام المفتوحة (غير المكتملة)."},
    "ta.assume.drafts_excluded": {"en": "Draft tasks are excluded.", "ar": "تم استبعاد المهام المسودة."},
    "ta.assume.me_is_all": {"en": "For the employer account, \"my tasks\" means all of the company's tasks.", "ar": "بالنسبة لحساب صاحب العمل، \"مهامي\" تعني جميع مهام الشركة."},
    "ta.assume.default_group_by": {"en": "I grouped the results by {dimension}.", "ar": "جمعت النتائج حسب {dimension}."},
    "ta.assume.default_limit": {"en": "I'm showing the first {limit}.", "ar": "أعرض أول {limit}."},
    "ta.caveat.rows_incomplete": {"en": "The task service returned {got} of {total} tasks, so the numbers may be slightly low.", "ar": "أعادت خدمة المهام {got} من أصل {total} مهمة، لذلك قد تكون الأرقام أقل قليلًا."},
    "ta.caveat.rows_capped": {"en": "I analyzed the first {kept} of {total} tasks.", "ar": "حللت أول {kept} مهمة من أصل {total}."},
    "ta.caveat.enrichment_capped": {"en": "I checked the activity history of {checked} of {candidates} tasks (those due earliest).", "ar": "راجعت سجل النشاط لـ {checked} من أصل {candidates} مهمة (الأقرب موعدًا)."},
    "ta.caveat.enrichment_partial": {"en": "Activity history couldn't be loaded for {failed} tasks.", "ar": "تعذر تحميل سجل النشاط لـ {failed} مهمة."},
    "ta.caveat.stale_unknown": {"en": "{count} tasks weren't checked for activity, so some of them may also be stale.", "ar": "لم تتم مراجعة نشاط {count} مهمة، لذلك قد يكون بعضها راكدًا أيضًا."},
    "ta.caveat.completion_time_unknown": {"en": "The completion time is unknown for {count} completed tasks.", "ar": "وقت الإكمال غير معروف لـ {count} مهمة مكتملة."},
    "ta.caveat.site_name_duplicated": {"en": "There are {count} sites named \"{name}\"; I included all of them.", "ar": "يوجد {count} مواقع باسم \"{name}\"، وقد شملتها جميعًا."},
    "ta.caveat.employee_name_duplicated": {"en": "There are {count} employees named \"{name}\"; I included all of them.", "ar": "يوجد {count} موظفين باسم \"{name}\"، وقد شملتهم جميعًا."},
    "ta.caveat.slow_site_lookup": {"en": "Grouping by site took longer than usual.", "ar": "استغرق التجميع حسب الموقع وقتًا أطول من المعتاد."},
    "ta.def.overdue_api_flag": {"en": "Overdue means past the due date and not completed, as on the Task Board (tasks pending approval aren't counted as overdue).", "ar": "المتأخرة تعني تجاوز موعد الاستحقاق دون اكتمال، كما في لوحة المهام (المهام بانتظار الموافقة لا تُحسب متأخرة)."},
    "ta.def.stale": {"en": "Stale means open with no activity or no status change for {days} days or more.", "ar": "الراكدة تعني مهمة مفتوحة بدون نشاط أو بدون تغيير في الحالة منذ {days} يومًا أو أكثر."},
    "ta.def.progress_subtasks_else_checklist": {"en": "Progress is based on subtasks, or on the checklist when a task has no subtasks.", "ar": "تُحسب نسبة الإنجاز من المهام الفرعية، أو من قائمة التحقق إذا لم تكن للمهمة مهام فرعية."},
    "ta.def.scheduled_overlap": {"en": "A task counts for a period when it's scheduled during it (between its start and due dates).", "ar": "تُحسب المهمة ضمن الفترة إذا كانت مجدولة خلالها (بين تاريخي البدء والاستحقاق)."},
    "ta.def.week_starts_sunday": {"en": "Weeks start on Sunday.", "ar": "يبدأ الأسبوع يوم الأحد."},
    "ta.def.drafts_excluded": {"en": "Draft tasks aren't included.", "ar": "لا تشمل الأرقام المهام المسودة."},
    "ta.def.exact_statuses": {"en": "Statuses are shown exactly; the Task Board's In progress column also includes tasks pending verification and awaiting the client.", "ar": "تُعرض الحالات كما هي؛ عمود \"قيد التنفيذ\" في لوحة المهام يشمل أيضًا المهام بانتظار التحقق وبانتظار العميل."},
    "ta.def.completed_at_from_activity": {"en": "Completion times come from each task's activity history.", "ar": "أوقات الإكمال مأخوذة من سجل نشاط كل مهمة."},
    "ta.def.assignee_multi_count": {"en": "Tasks with several assignees are counted for each of them.", "ar": "المهام المسندة لأكثر من موظف تُحسب لكل منهم."},
    "ta.def.aggregate_counts": {"en": "Totals come from the Task Board's own counts, which include draft tasks.", "ar": "الإجماليات من عدادات لوحة المهام نفسها، وهي تشمل المهام المسودة."},

    # --- Tasks analyzer: errors (P09) ---
    "ta.error.no_access": {"en": "I can't read tasks with your current session. Please sign in again and retry.", "ar": "لا يمكنني قراءة المهام بالجلسة الحالية. من فضلك سجّل الدخول مرة أخرى وحاول مجددًا."},
    "ta.error.unavailable": {"en": "The task service isn't responding right now. Please try again in a moment.", "ar": "خدمة المهام لا تستجيب حاليًا. من فضلك حاول مرة أخرى بعد قليل."},
    "ta.error.bad_request": {"en": "Something went wrong while reading tasks. Please rephrase or try again.", "ar": "حدث خطأ أثناء قراءة المهام. من فضلك أعد صياغة السؤال أو حاول مجددًا."},
    "ta.error.unexpected": {"en": "Something went wrong on my side while analyzing tasks. Please try again.", "ar": "حدث خطأ لدي أثناء تحليل المهام. من فضلك حاول مرة أخرى."},

    # --- Tasks analyzer: detail template labels (not in the P08 spec tables) ---
    "ta.tpl.detail.status": {"en": "Status: {value}", "ar": "الحالة: {value}"},
    "ta.tpl.detail.due": {"en": "Due: {date}", "ar": "الاستحقاق: {date}"},
    "ta.tpl.detail.due_overdue": {"en": "Due: {date} ({days} days overdue)", "ar": "الاستحقاق: {date} (متأخرة {days} يوم)"},
    "ta.tpl.detail.progress": {"en": "Progress: {pct}% ({done}/{total} {unit})", "ar": "نسبة الإنجاز: {pct}% ({done}/{total} {unit})"},
    "ta.tpl.detail.unit_subtasks": {"en": "subtasks", "ar": "مهام فرعية"},
    "ta.tpl.detail.unit_checklist": {"en": "checklist items", "ar": "بنود"},
    "ta.tpl.detail.checklist": {"en": "Checklist: {done}/{total}", "ar": "قائمة التحقق: {done}/{total}"},
    "ta.tpl.detail.last_activity": {"en": "Last activity: {date}", "ar": "آخر نشاط: {date}"},
    "ta.tpl.detail.status_since": {"en": "In this status since: {date}", "ar": "في هذه الحالة منذ: {date}"},
    "ta.tpl.detail.subtasks": {"en": "Subtasks:", "ar": "المهام الفرعية:"},

    # --- Tasks analyzer: PDF export (P14) ---
    "ta.export.ready": {"en": "Your report with {n} questions is ready to download.", "ar": "تقريرك الذي يضم {n} أسئلة جاهز للتنزيل."},
    "ta.export.empty": {"en": "There's nothing to export yet. Ask me a question about your tasks first, then ask for the PDF.", "ar": "لا يوجد ما يمكن تصديره بعد. اسألني أولًا عن مهامك، ثم اطلب ملف PDF."},
    "ta.export.unavailable": {"en": "Exporting isn't available right now. Please try again later.", "ar": "التصدير غير متاح حاليًا. من فضلك حاول لاحقًا."},
    "ta.report.col.task": {"en": "Task", "ar": "المهمة"},
    "ta.report.col.subtask": {"en": "Subtask", "ar": "المهمة الفرعية"},
    "ta.report.col.status": {"en": "Status", "ar": "الحالة"},
    "ta.report.col.priority": {"en": "Priority", "ar": "الأولوية"},
    "ta.report.col.due": {"en": "Due", "ar": "الاستحقاق"},
    "ta.report.col.site": {"en": "Site", "ar": "الموقع"},
    "ta.report.col.assignees": {"en": "Assignees", "ar": "المسند إليهم"},
    "ta.report.col.assignee": {"en": "Assignee", "ar": "المسند إليه"},
    "ta.report.col.lead": {"en": "Lead", "ar": "المسؤول"},
    "ta.report.col.days_overdue": {"en": "Days overdue", "ar": "أيام التأخير"},
    "ta.report.col.idle_days": {"en": "Days without activity", "ar": "أيام دون نشاط"},
    "ta.report.col.days_in_status": {"en": "Days in status", "ar": "أيام في الحالة"},
    "ta.report.col.progress": {"en": "Progress", "ar": "نسبة الإنجاز"},
    "ta.report.col.completed": {"en": "Completed", "ar": "تاريخ الإكمال"},
    "ta.report.col.parent": {"en": "Parent task", "ar": "المهمة الرئيسية"},
    "ta.report.col.field": {"en": "Field", "ar": "البند"},
    "ta.report.col.value": {"en": "Value", "ar": "القيمة"},
    "ta.report.checklist": {"en": "Checklist", "ar": "قائمة التحقق"},
    "ta.report.subtasks": {"en": "Subtasks", "ar": "المهام الفرعية"},
    "ta.report.last_activity": {"en": "Last activity", "ar": "آخر نشاط"},
    "ta.report.status_since": {"en": "In this status since", "ar": "في هذه الحالة منذ"},
    "ta.report.notes": {"en": "Notes", "ar": "ملاحظات"},

    # --- Reporting: PDF chrome (app/reporting) ---
    "rp.title": {"en": "Analytics report", "ar": "تقرير التحليلات"},
    "rp.generated": {"en": "Generated {date}", "ar": "أُنشئ في {date}"},
    "rp.questions": {"en": "{n} questions", "ar": "{n} أسئلة"},
    "rp.contents": {"en": "Contents", "ar": "المحتويات"},
    "rp.question": {"en": "Question {n}", "ar": "السؤال {n}"},
    "rp.answer": {"en": "Answer", "ar": "الإجابة"},
    "rp.asked_at": {"en": "Asked {date}", "ar": "سُئل في {date}"},
    "rp.data_as_of": {"en": "Data as of {date}", "ar": "البيانات حتى {date}"},
    "rp.showing": {"en": "Showing {shown} of {total}.", "ar": "يُعرض {shown} من أصل {total}."},
    "rp.page": {"en": "Page", "ar": "صفحة"},
}


    
def llm_domain_terms_instruction(*, lang: str) -> str:
    """
    LLM-only terminology guidance (NOT deterministic mapping).
    We do not translate in code; we instruct the LLM to translate naturally.
    """
    if not lang.startswith("ar"):
        return ""

    return (
        "\n\nArabic terminology requirement:\n"
        "- Write the user-facing text in Arabic.\n"
        "- Translate GeoInTime domain terms naturally into Arabic (do not leave them in English).\n"
        "- If you must mention an English system keyword, include it after the Arabic term in parentheses.\n"
        "- Examples (non-exhaustive):\n"
        "  • workplan → استخدم المقابل العربي مثل: خطة عمل (workplan)\n"
        "  • shift → استخدم المقابل العربي مثل: وردية (shift)\n"
        "  • office → استخدم المقابل العربي مثل: مكتب (office)\n"
        "- Apply the same rule to similar domain terms (employee, attendance, clock-in/out, remote, default, etc.).\n"
    )


def lang_from_context(context: Mapping[str, Any] | None) -> str:
    """Return 'ar' or 'en' based on precomputed context['language']."""
    if not context:
        return "en"
    lang = str(context.get("language") or "en").lower().strip()
    return "ar" if lang.startswith("ar") else "en"


def has_key(key: str) -> bool:
    """True if `key` has a text (used to skip codes that have none)."""
    return key in _STRINGS


def t(key: str, *, lang: str = "en", **kwargs: Any) -> str:
    """Translate a key. Falls back to English if missing."""
    bucket = _STRINGS.get(key) or {}
    template = bucket.get(lang) or bucket.get("en") or key
    try:
        return template.format(**kwargs)
    except Exception:
        # Don't crash the app due to a bad format string.
        return template
