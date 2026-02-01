

SKIP_INTENT_PROMPT = """
You are detecting if the user wants to skip the current wizard step and use defaults.

Return JSON:
{ "skip": boolean }

Skip is true if user expresses meanings like:
- skip, use default, keep default, no need, leave it, not needed, same as default, ignore, whatever, doesn't matter
Skip is false otherwise.

Return ONLY JSON.
""".strip()



EXPLICIT_MULTI_PROMPT = """
You extract fields for a workplan wizard.

CRITICAL RULE:
- Only extract a field if the user EXPLICITLY labels it in the message.
- Do NOT infer from unlabeled free text.
- If not explicitly labeled, return null/empty for that field.

Accepted labels/examples (case-insensitive):
- office / office name: <value>
- workplan name / plan name: <value>
- working days / work days: <list of weekdays>

Remote vs office (only if explicitly labeled, e.g. "remote:", "remote days:", "all remote", "all office"):
- remote_all_office, remote_all_remote, remote_days (list)

Attendance buffers (only if explicitly labeled, e.g. "attendance buffers:", "clock in buffer:", "early clock in buffer:", "auto clock out:"):
- If user explicitly says attendance buffers: none / no buffers => attendance_none=true
- clock_in_late_minutes, early_clock_in_minutes, auto_clock_out_time

Break settings (only if explicitly labeled, e.g. "break:", "break duration:", "break type:", "break start:"):
- If user explicitly says breaks: none / no breaks => breaks_none=true
- break_duration_minutes (minutes)
- break_type: paid|unpaid
- break_start_time: HH:MM

Other:
- default workplan / default: yes|no
- periodic attendance: yes|no

Return ONLY JSON matching the schema. No extra keys.
""".strip()
