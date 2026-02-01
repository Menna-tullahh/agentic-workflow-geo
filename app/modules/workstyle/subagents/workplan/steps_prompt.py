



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
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 2:
        return (
            "You are extracting Step 2 for a workplan wizard.\n"
            "Step 2 is ONLY workplan name.\n"
            "Extract: workplan_name (string).\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 3:
        return (
            "You are extracting Step 3 for a workplan wizard.\n"
            "Step 3 is working days.\n"
            "Extract: work_days (list of weekday names).\n"
            "Also extract week_start_day ONLY if explicitly provided as 'week start: <weekday>'.\n"
            "If week_start_day is not explicit, leave it null (the app will derive it from work_days).\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 4:
        return (
            "You are extracting Step 4 for a workplan wizard.\n"
            "Step 4 asks which working days are REMOTE (others are office).\n"
            "User can reply:\n"
            "- 'no remote' / 'all office'\n"
            "- 'all remote'\n"
            "- a list of weekdays to mark as remote\n"
            "Extract:\n"
            "- all_office (boolean)\n"
            "- all_remote (boolean)\n"
            "- remote_days (list of weekday names)\n"
            "Set answered=true if any of the above is clearly provided.\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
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
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 6:
        return (
            "You are extracting Step 6 for a workplan wizard.\n"
            "Step 6 is break settings with possible fields:\n"
            "- duration_minutes (int minutes)\n"
            "- break_type: paid|unpaid\n"
            "- start_time: HH:MM 24h\n"
            "Only extract what the user actually provided.\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 7:
        return (
            "You are extracting Step 7 for a workplan wizard.\n"
            "Extract: is_default (boolean).\n"
            "Also detect cancel/restart.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 8:
        return (
            "You are extracting Step 8 for a workplan wizard.\n"
            "Extract: periodic_attendance (boolean).\n"
            "Also detect cancel/restart.\n"
            "Return ONLY JSON matching the schema."
        )
    return "Return ONLY JSON matching the schema."
