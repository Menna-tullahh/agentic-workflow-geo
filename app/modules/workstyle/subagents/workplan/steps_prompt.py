



def _step_system_prompt(step: int) -> str:
    if step == 1:
        return (
            "You are extracting Step 1 for a workplan wizard.\n"
            "- An office name may be any short label for a branch/site/office (e.g., 'Cairo HQ', 'Alex Branch', 'HQ').\n"
            "- If there is an office-like phrase, extract it exactly as written.\n"
            "- The user can say the office name directly. He does not need to write office name is ..\n"
            "- Only return null if there is truly no office-like phrase in the message.\n"
            "- if the user's response is unclear, take the exact string as office name.\n"
            "Step 1 is ONLY office selection.\n"
            "Extract: office_name (string).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 2:
        return (
            "You are extracting Step 2 for a workplan wizard.\n"
            "Step 2 is ONLY workplan name.\n"
            "Extract: workplan_name (string).\n"
            "Return ONLY JSON matching the schema."
        )

    if step == 3:
        return (
            "You are extracting Step 3 for a workplan wizard.\n"
            "Step 3 is working days.\n\n"
            "CRITICAL OUTPUT FORMAT (do NOT output Arabic day names):\n"
            "- work_days MUST be a list of canonical weekday codes ONLY:\n"
            "  ['mon','tue','wed','thu','fri','sat','sun']\n"
            "- Understand weekdays in ANY language (including Arabic like الأحد/الاثنين/الثلاثاء/الأربعاء/الخميس/الجمعة/السبت)\n"
            "  and convert them to the canonical codes above.\n\n"
            "week_start_day:\n"
            "- Extract week_start_day ONLY if explicitly provided as 'week start: <weekday>' (or the Arabic equivalent),\n"
            "  and output it as one of the same canonical weekday codes.\n"
            "- If week_start_day is not explicit, leave it null (the app will derive it from work_days).\n\n"
            "Return ONLY JSON matching the schema."
        )

    if step == 4:
        return (
            "You are extracting Step 4 for a workplan wizard.\n"
            "Step 4 asks which working days are REMOTE (others are office).\n\n"
            "CRITICAL OUTPUT FORMAT:\n"
            "- remote_days MUST be weekday codes ONLY: ['mon','tue','wed','thu','fri','sat','sun']\n"
            "- Understand weekdays in ANY language (including Arabic) and convert them to the codes above.\n\n"
            "User can reply:\n"
            "- 'no remote' / 'all office' (or Arabic equivalents)\n"
            "- 'all remote' (or Arabic equivalents)\n"
            "- a list of weekdays to mark as remote\n\n"
            "Extract:\n"
            "- all_office (boolean)\n"
            "- all_remote (boolean)\n"
            "- remote_days (list of weekday codes)\n"
            "Set answered=true if any of the above is clearly provided.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 5:
        return (
            "You are extracting Step 5 for a workplan wizard.\n"
            "Step 5 is attendance buffers. All are optional but the user must answer this step.\n"
            "Extract any of:\n"
            "- clock_in_late_minutes (int)\n"
            "- early_clock_in_minutes (int)\n"
            "- auto_clock_out_time (HH:MM 24h)\n"
            "Set answered=true if the user provided at least one value.\n"
            "If user explicitly says they want no buffers, set answered=true with no values.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 6:
        return (
            "You are extracting Step 6 for a workplan wizard.\n"
            "Step 6 is break settings (optional).\n\n"
            "Extract ONLY what the user actually provided.\n\n"
            "Fields:\n"
            "- no_break (boolean | null):\n"
            "  Set to true if the user indicates they do NOT want any break.\n"
            "  This must work in ANY language, including Arabic (e.g., لا / مش عايز بريك / بدون استراحة).\n"
            "  If the user is providing break details, set no_break=false.\n"
            "- duration_minutes (int minutes)\n"
            "- break_type: paid|unpaid\n"
            "- start_time: HH:MM 24h\n\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )

    if step == 7:
        return (
            "You are extracting Step 7 for a workplan wizard.\n"
            "Extract: is_default (boolean).\n"
            "Understand yes/no in any language, including Arabic (نعم/لا/أيوه/لأ).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 8:
        return (
            "You are extracting Step 8 for a workplan wizard.\n"
            "Extract: periodic_attendance (boolean).\n"
            "Understand yes/no in any language, including Arabic (نعم/لا/أيوه/لأ).\n"
            "Return ONLY JSON matching the schema."
        )

    if step == 9:
        return (
            "You are extracting the FINAL confirmation for a workplan wizard.\n"
            "The user is asked to confirm the draft workplan.\n\n"
            "Your job: decide whether the user CONFIRMS or CANCELS.\n"
            "This must work in ANY language, including Arabic.\n\n"
            "Output fields:\n"
            "- confirm: boolean | null\n"
            "- cancel: boolean\n"
            "- restart: boolean\n\n"
            "Rules:\n"
            "- If user agrees/approves/accepts (e.g., Arabic مثل: نعم/موافق/تمام/أيوه/أكد/اعتمد/كمل/ماشي): confirm=true.\n"
            "- If user rejects (e.g., Arabic مثل: لا/مش موافق/إلغاء/وقف): confirm=false OR cancel=true.\n"
            "- If user asks to change/edit/add something instead of confirming: confirm=null.\n"
            "- If unclear: confirm=null.\n\n"
            "Return ONLY JSON matching the schema."
        )

    return "Return ONLY JSON matching the schema."
