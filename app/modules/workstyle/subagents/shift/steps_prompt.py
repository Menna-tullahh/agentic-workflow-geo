def _step_system_prompt(step: int) -> str:
    if step == 1:
        return (
            "You are extracting Step 1 for a shift wizard.\n"
            "Step 1 is ONLY shift name.\n"
            "Extract: shift_name (string).\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 2:
        return (
            "You are extracting Step 2 for a shift wizard.\n"
            "Step 2 is recurrence type.\n"
            "Valid values:\n"
            "- one time\n or one_time\n"
            "- weekly\n"
            "- monthly\n"
            "Extract: recurring_choice.\n"
            "This choice may be anything indicating one time, one_time, once, weekly, each week, every week, monthly, each month, every month and so on.\n"
            "Also detect: cancel, restart.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 3:
        return (
            "You are extracting Step 3 for a shift wizard.\n"
            "If recurrence is one_time: extract date (YYYY-MM-DD).\n"
            "If recurring: extract start_date and end_date (YYYY-MM-DD).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 4:
        return (
            "You are extracting Step 4 for a shift wizard.\n"
            "Extract: start_time and end_time in 24h HH:MM.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 5:
        return (
            "You are extracting Step 5 for a shift wizard.\n"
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
    if step == 6:
        return (
            "You are extracting Step 6 for a shift wizard.\n"
            "- A team name may be ANY label for a team/group/department (e.g., 'human resources', 'devops', 'team 1', 'بب', '10 hours').\n"
            "- Team names can be weird and do NOT follow strict criteria.\n"
            "- If there is a team-like phrase, extract it exactly as written.\n"
            "- The user can say the team name directly. He does not need to write 'team name is ...'.\n"
            "- Only return null if there is truly no team-like phrase in the message.\n"
            "- If the user's response is unclear, take the exact string as team_name.\n"
            "Step 6 is ONLY team selection.\n"
            "Extract: team_name (string).\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 7:
        return (
            "You are extracting Step 7 for a shift wizard.\n"
            "User can provide:\n"
            "- 'all' to select all employees\n"
            "- list of employee names\n"
            "- list of employee ids\n"
            "Extract: all_employees, employee_names, employee_ids.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 8:
        return (
            "You are extracting Step 8 for a shift wizard.\n"
            "Break type is optional.\n"
            "If user wants to skip breaks, set skip=true.\n"
            "Otherwise extract break_type: paid or unpaid.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 9:
        return (
            "You are extracting Step 9 for a shift wizard.\n"
            "Break duration is optional if breaks are skipped.\n"
            "Extract duration_minutes as integer minutes.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 10:
        return (
            "You are extracting Step 10 for a shift wizard.\n"
            "User can confirm draft or publish.\n"
            "Set:\n"
            "- confirm=true if user confirms\n"
            "- publish=true if user wants publish\n"
            "- save_draft=true if user wants draft\n"
            "Also detect cancel/restart.\n"
            "Return ONLY JSON matching the schema."
        )
    return "Return ONLY JSON matching the schema."
