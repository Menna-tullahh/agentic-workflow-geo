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


def t(key: str, *, lang: str = "en", **kwargs: Any) -> str:
    """Translate a key. Falls back to English if missing."""
    bucket = _STRINGS.get(key) or {}
    template = bucket.get(lang) or bucket.get("en") or key
    try:
        return template.format(**kwargs)
    except Exception:
        # Don't crash the app due to a bad format string.
        return template
