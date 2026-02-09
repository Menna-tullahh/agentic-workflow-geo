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
    "workstyle.cancelled": {
        "en": "Okay — cancelled.",
        "ar": "حسنًا — تم الإلغاء.",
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
