from __future__ import annotations


TEAM_MULTI_EXTRACT_PROMPT = """
You extract fields for an Add Team wizard.

CRITICAL RULE:
- Only extract a field if the user EXPLICITLY labels it or it is clearly identifiable in context.
- Do NOT infer from unlabeled free text unless there is only ONE field being discussed.

Accepted labels/examples (case-insensitive):
- team name / name: <value>
- office / office name: <value>
- manager / manager name: <value>
- overtime / overtime allowed / is overtime allowed: yes|no|true|false
- locations / location: <comma-separated names or list>

Return ONLY JSON matching the schema. No extra keys.
""".strip()


TEAM_SKIP_INTENT_PROMPT = """
You are detecting if the user wants to skip the current wizard step and use defaults.

Return JSON:
{ "skip": boolean }

Skip is true if user expresses meanings like:
- skip, use default, keep default, no need, leave it, not needed, ignore, whatever, doesn't matter, none, empty, no
Skip is false otherwise.

Return ONLY JSON.
""".strip()


TEAM_QUESTION_DETECT_PROMPT = """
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
            "You are extracting Step 1 for an Add Team wizard.\n"
            "Step 1 is the team name (a short label for the team).\n"
            "- The user can say the name directly without labeling it.\n"
            "- If there is a team-name-like phrase, extract it exactly as written.\n"
            "- Only return null if there is truly no name-like phrase.\n"
            "Extract: team_name (string).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 2:
        return (
            "You are extracting Step 2 for an Add Team wizard.\n"
            "Step 2 is the office name (optional).\n"
            "- The user can say the office name directly.\n"
            "- If user wants to skip, return null.\n"
            "Extract: office_name (string or null).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 3:
        return (
            "You are extracting Step 3 for an Add Team wizard.\n"
            "Step 3 is the manager name (optional, a person's name).\n"
            "- The user can say the name directly.\n"
            "- If user wants to skip, return null.\n"
            "Extract: manager_name (string or null).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 4:
        return (
            "You are extracting Step 4 for an Add Team wizard.\n"
            "Step 4 is whether overtime is allowed (optional, yes/no).\n"
            "- true if user says yes, allow, allowed, enabled.\n"
            "- false if user says no, not allowed, disabled.\n"
            "- null if user wants to skip or is unclear.\n"
            "Extract: is_overtime_allowed (boolean or null).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 5:
        return (
            "You are extracting Step 5 for an Add Team wizard.\n"
            "Step 5 is a list of location names (optional).\n"
            "- The user may provide one or more location names separated by commas.\n"
            "- If user wants to skip, return null.\n"
            "Extract: locations (list of strings or null).\n"
            "Return ONLY JSON matching the schema."
        )
    return "Return ONLY JSON matching the schema."
