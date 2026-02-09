
from app.memory.wizard import WizardState
from app.modules.workstyle.subagents.workplan.utils import _WEEKDAY_FULL, summarize_draft
from app.modules.workstyle.subagents.workplan.workplan_wizard import _current_break_substep


def wizard_prompt(wizard: WizardState, *, lang: str = "en") -> str:
    d = wizard.draft
    step = wizard.step

    if wizard.status == "awaiting_confirmation":
        if lang == "ar":
            return (
                "يرجى مراجعة مسودة الـ Workplan أدناه ثم الرد بـ 'confirm' لإنشائها، أو 'no' للإلغاء.\n\n"
                + summarize_draft(d)
            )
        return (
            "Please review the workplan draft below and reply with 'confirm' to create it, or 'no' to cancel.\n\n"
            + summarize_draft(d)
        )

    if step == 1:
        # If we proposed a best match and need the user to confirm
        if d.get("office_needs_confirmation") is True and d.get("office_candidate"):
            cand = d["office_candidate"]
            suggested_name = cand.get("name", "(unknown)")
            if lang == "ar":
                return (
                    "الخطوة 1/8 — اختيار المكتب\n"
                    "لم يتم العثور على مكتب بهذا الاسم بالضبط.\n"
                    "هذا أفضل تطابق وجدته:\n\n"
                    f"- المكتب المقترح: {suggested_name}\n\n"
                    "اكتب 'confirm' لاستخدام هذا المكتب، أو اكتب اسم مكتب آخر."
                )
            return (
                "Step 1/8 — Select office\n"
                "No offices were found with this exact name.\n"
                "Here is the best match I found:\n\n"
                f"- Suggested office: {suggested_name}\n\n"
                "Reply 'confirm' to use this office, or type another office name."
            )

        # If there is no match at all (front-end already shows office options)
        if d.get("office_no_match"):
            if lang == "ar":
                return (
                    "الخطوة 1/8 — اختيار المكتب\n"
                    "لم يتم العثور على مكتب مطابق.\n"
                    "يرجى اختيار أحد المكاتب المتاحة في القائمة، "
                    "أو اكتب اسم مكتب آخر."
                )
            return (
                "Step 1/8 — Select office\n"
                "No matching office was found.\n"
                "Please choose one of the available offices shown in the list, "
                "or type another office name."
            )

        # Default prompt
        if lang == "ar":
            return (
                "الخطوة 1/8 — اختيار المكتب\n"
                "اكتب اسم المكتب.\n"
                "مثال: Cairo HQ"
            )
        return (
            "Step 1/8 — Select office\n"
            "Provide the office name.\n"
            "Example: Cairo HQ"
        )

    if step == 2:
        if lang == "ar":
            return (
                "الخطوة 2/8 — اسم الـ Workplan\n"
                "اكتب اسم الـ Workplan.\n"
                "مثال: Engineering Standard Plan"
            )
        return (
            "Step 2/8 — Workplan name\n"
            "Provide the workplan name.\n"
            "Example: Engineering Standard Plan"
        )

    if step == 3:
        if lang == "ar":
            return (
                "الخطوة 3/8 — أيام العمل\n"
                "اكتب أيام العمل (على الأقل يوم واحد).\n"
                "سيتم اشتقاق يوم بداية الأسبوع من أول يوم تذكره،\n"
                "إلا إذا كتبت صراحة: week start: <weekday>\n\n"
                "أمثلة:\n"
                "- Sat Sun Mon Tue Wed\n"
                "- Week start: Saturday; Working days: Sat Sun Mon Tue Wed"
            )
        return (
            "Step 3/8 — Working days\n"
            "Provide the working days (at least one weekday).\n"
            "The week start day will be derived from your input (the first day you mention),\n"
            "unless you explicitly write: week start: <weekday>\n\n"
            "Examples:\n"
            "- Sat Sun Mon Tue Wed\n"
            "- Week start: Saturday; Working days: Sat Sun Mon Tue Wed"
        )

    if step == 4:
        work_days = d.get("work_days") or []
        days_txt = ", ".join(_WEEKDAY_FULL.get(x, x) for x in work_days) if work_days else "(no working days set yet)"
        if lang == "ar":
            return (
                "الخطوة 4/8 — أيام العمل عن بُعد\n"
                "أي من أيام العمل هي REMOTE؟ باقي الأيام ستكون OFFICE.\n\n"
                f"أيام العمل: {days_txt}\n\n"
                "اكتب أحد الخيارات:\n"
                "- 'no remote' (كلها في المكتب)\n"
                "- 'all remote'\n"
                "- قائمة بأيام الـ remote\n"
                "مهم: لا تذكر أيامًا خارج أيام العمل المحددة."
            )
        return (
            "Step 4/8 — Remote days\n"
            "Which of the working days are REMOTE? All other working days will be OFFICE.\n\n"
            f"Working days: {days_txt}\n\n"
            "Reply with one of:\n"
            "- 'no remote' (all office)\n"
            "- 'all remote'\n"
            "- list remote days\n"
            "Important: You must not include days outside the working days."
        )

    if step == 5:
        if lang == "ar":
            return (
                "الخطوة 5/8 — سماحيات الحضور (Buffers)\n"
                "اكتب أيًا من التالي (أو اكتب صراحة 'no buffers'):\n"
                "- Clock-in buffer (دقائق التأخير)\n"
                "- Early clock-in buffer (دقائق الدخول المبكر)\n"
                "- Auto clock-out time (HH:MM)\n\n"
                "أمثلة:\n"
                "- Clock in buffer: 10\n"
                "- Early clock in buffer: 15\n"
                "- Auto clock out: 18:00\n"
                "- No buffers"
            )
        return (
            "Step 5/8 — Attendance buffers\n"
            "Provide any of the following (or explicitly say 'no buffers'):\n"
            "- Clock-in buffer (late minutes)\n"
            "- Early clock-in buffer (minutes)\n"
            "- Auto clock-out time (HH:MM)\n\n"
            "Examples:\n"
            "- Clock in buffer: 10\n"
            "- Early clock in buffer: 15\n"
            "- Auto clock out: 18:00\n"
            "- No buffers"
        )

    if step == 6:
        bs = d.get("break_settings") or {}
        if bs.get("answered") is True or bs.get("skipped") is True:
            # In practice advance_until_blocked should not leave us here, but keep safe.
            return "الخطوة 6/8 — إعدادات الاستراحة مكتملة." if lang == "ar" else "Step 6/8 — Break settings completed."

        sub = _current_break_substep(d)
        if sub == 1:
            if lang == "ar":
                return (
                    "الخطوة 6/8 — إعدادات الاستراحة (اختياري)\n"
                    "اكتب مدة الاستراحة (مثل '30 minutes' أو '1 hour')، أو اكتب 'skip' لعدم وجود استراحة."
                )
            return (
                "Step 6/8 — Break settings (optional)\n"
                "Enter break duration (e.g. '30 minutes' or '1 hour'), or type 'skip' for no breaks."
            )
        if sub == 2:
            if lang == "ar":
                return (
                    "الخطوة 6/8 — إعدادات الاستراحة\n"
                    "لقد أدخلت مدة الاستراحة. الآن أدخل نوع الاستراحة: 'paid' أو 'unpaid'."
                )
            return (
                "Step 6/8 — Break settings\n"
                "You entered a break duration. Now enter the break type: 'paid' or 'unpaid'."
            )
        # sub == 3
        if lang == "ar":
            return (
                "الخطوة 6/8 — إعدادات الاستراحة\n"
                "اختياري: أدخل وقت بداية الاستراحة (مثل '13:00' أو '1pm')، أو اكتب 'skip' للمتابعة بدون وقت بداية."
            )
        return (
            "Step 6/8 — Break settings\n"
            "Optional: enter break start time (e.g. '13:00' or '1pm'), or type 'skip' to continue without a start time."
        )

    if step == 7:
        if lang == "ar":
            return (
                "الخطوة 7/8 — الـ Workplan الافتراضي\n"
                "هل تريد جعل هذا الـ Workplan افتراضيًا للموظفين الجدد؟\n"
                "اكتب 'yes' أو 'no'."
            )
        return (
            "Step 7/8 — Default workplan\n"
            "Set this as the default workplan for new employees?\n"
            "Reply 'yes' or 'no'."
        )
    if step == 8:
        if lang == "ar":
            return (
                "الخطوة 8/8 — الحضور الدوري\n"
                "هل تريد تفعيل الحضور الدوري؟\n"
                "إذا كان مفعّلًا، سيستلم الموظفون 3 إشعارات عشوائية ويجب عليهم الرد للتأكيد أنهم يعملون.\n"
                "اكتب 'yes' أو 'no'."
            )
        
        return (
            "Step 8/8 — Periodic attendance\n"
            "Enable periodic attendance?\n"
            "If enabled, employees receive 3 random notifications and must reply to confirm they are working.\n"
            "Reply 'yes' or 'no'."
        )
    if step == 9:
        if lang == "ar":
            return (
                "راجع المسودة التالية لخطة العمل.\n\n"
                "إذا كانت صحيحة، اكتب مثلاً: **موافق** / **تمام** / **أكد** (أو اكتب **confirm**).\n"
                "إذا تريد تعديل شيء، اكتب التعديل المطلوب مباشرة.\n"
                "للإلغاء اكتب: **إلغاء** (أو **cancel**).\n"
            )
        return (
            "Review the draft.\n\n"
            "Type **confirm** to proceed, or write the edits you want.\n"
            "Type **cancel** to stop.\n"
        )

        