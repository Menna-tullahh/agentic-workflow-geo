from __future__ import annotations


OFFICE_MULTI_EXTRACT_PROMPT = """
You extract fields for an Add Office wizard.

CRITICAL RULE:
- Only extract a field if the user EXPLICITLY labels it or it is clearly identifiable in context.
- Do NOT infer from unlabeled free text unless there is only ONE field being discussed.

Accepted labels/examples (case-insensitive):
- office name / name: <value>
- country: <value>
- city: <value>
- area / district / zone: <value>
- address / location: <value>
- manager / manager name: <value>
- timezone / time zone / tz: <value>

Return ONLY JSON matching the schema. No extra keys.
""".strip()


OFFICE_SKIP_INTENT_PROMPT = """
You are detecting if the user wants to skip the current wizard step and use defaults.

Return JSON:
{ "skip": boolean }

Skip is true if user expresses meanings like:
- skip, use default, keep default, no need, leave it, not needed, ignore, whatever, doesn't matter, none, empty, no
Skip is false otherwise.

Return ONLY JSON.
""".strip()


OFFICE_QUESTION_DETECT_PROMPT = """
You detect whether the user is asking a question or requesting help/explanation,
rather than providing data for a wizard step.

Return JSON:
{ "is_question": boolean }

is_question is true if:
- User asks a question (how, what, why, where, when, which, can, does, is it, etc.)
- User requests help, explanation, clarification, or documentation
- User asks about policies, rules, or how something works

is_question is false if:
- User provides a name, value, or data entry
- User says skip, confirm, done, yes, no
- User provides any kind of information or selection

Return ONLY JSON.
""".strip()


def step_system_prompt(step: int) -> str:
    if step == 1:
        return (
            "You are extracting Step 1 for an Add Office wizard.\n"
            "Step 1 is the office name (a short label for a branch/site/office).\n"
            "- The user can say the name directly without labeling it.\n"
            "- If there is an office-like phrase, extract it exactly as written.\n"
            "- Only return null if there is truly no name-like phrase.\n"
            "Extract: name (string).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 2:
        return (
            "You are extracting Step 2 for an Add Office wizard.\n"
            "Step 2 is the country where the office is located.\n"
            "- The user can say the country directly.\n"
            "Extract: country (string).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 3:
        return (
            "You are extracting Step 3 for an Add Office wizard.\n"
            "Step 3 is the city where the office is located.\n"
            "- The user can say the city directly.\n"
            "Extract: city (string).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 4:
        return (
            "You are extracting Step 4 for an Add Office wizard.\n"
            "Step 4 is the area/district (optional).\n"
            "- The user can say the area directly.\n"
            "- If user wants to skip, return null.\n"
            "Extract: area (string or null).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 5:
        return (
            "You are extracting Step 5 for an Add Office wizard.\n"
            "Step 5 is the full street address (optional).\n"
            "- The user can say the address directly.\n"
            "- If user wants to skip, return null.\n"
            "Extract: address (string or null).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 6:
        return (
            "You are extracting Step 6 for an Add Office wizard.\n"
            "Step 6 is the manager name (optional, a person's name).\n"
            "- The user can say the name directly.\n"
            "- If user wants to skip, return null.\n"
            "Extract: manager (string or null).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 7:
        return (
            "You are extracting Step 7 for an Add Office wizard.\n"
            "Step 7 is the office timezone (e.g. Africa/Cairo, America/New_York, UTC+2, Europe/London).\n"
            "- The user may provide an IANA timezone name or UTC offset.\n"
            "- Extract the timezone string exactly as provided.\n"
            "- Only return null if there is truly no timezone-like phrase.\n"
            "Extract: timezone (string or null).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 8:
        return (
            "You are extracting Step 8 for an Add Office wizard.\n"
            "Step 8 asks whether daylight saving time (DST) should be enabled for this office.\n"
            "- Return true if the user says yes, enable, apply, use DST, etc.\n"
            "- Return false if the user says no, disable, skip, don't apply, etc.\n"
            "- If the user skips or says nothing meaningful, return false.\n"
            "Extract: is_dst_applied (boolean or null).\n"
            "Return ONLY JSON matching the schema."
        )
    return "Return ONLY JSON matching the schema."
