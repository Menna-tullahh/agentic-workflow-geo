
from app.modules.workstyle.subagents.workplan.contracts import Step1Extract, Step2Extract, Step3Extract, Step4Extract, Step5Extract, Step6Extract, Step7Extract, Step8Extract
import re
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from app.modules.workstyle.subagents.workplan.utils import extract_weekdays, normalize_weekday, parse_bool_from_text, parse_break_type, parse_minutes, parse_time_hhmm


def _heuristic_step1(text: str) -> Step1Extract:
    t = (text or "").strip()
    lower = t.lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    office_name: Optional[str] = None
    m = re.search(r"\boffice\b\s*[:=]?\s*([\w\-\s]{2,})", t, flags=re.IGNORECASE)
    if m:
        office_name = m.group(1).strip().strip(". ")

    quoted = re.findall(r"\"([^\"]+)\"|'([^']+)'", t)
    flat = [a or b for a, b in quoted]
    if len(flat) >= 1:
        office_name = office_name or flat[0]

    return Step1Extract(office_name=office_name, cancel=cancel, restart=restart)


def _heuristic_step2(text: str) -> Step2Extract:
    t = (text or "").strip()
    lower = t.lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    quoted = re.findall(r"\"([^\"]+)\"|'([^']+)'", t)
    flat = [a or b for a, b in quoted]
    if flat:
        return Step2Extract(workplan_name=flat[0].strip(), cancel=cancel, restart=restart)

    m = re.search(r"\b(workplan\s*name|plan\s*name|name)\b\s*[:=]?\s*(.+)$", t, flags=re.IGNORECASE)
    if m:
        name = (m.group(2) or "").strip().strip(". ")
        return Step2Extract(workplan_name=name or None, cancel=cancel, restart=restart)

    if 2 <= len(t) <= 80 and "?" not in t:
        return Step2Extract(workplan_name=t.strip().strip(". "), cancel=cancel, restart=restart)

    return Step2Extract(workplan_name=None, cancel=cancel, restart=restart)


def _heuristic_step3(text: str) -> Step3Extract:
    """
    Working days + week start derived from the same input.
    - If user explicitly writes "week start: <weekday>" prefer it.
    - Otherwise week_start_day = first weekday mentioned in the working days list.
    """
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    days = extract_weekdays(lower)
    # Also support comma-separated short forms like "sat,sun,mon"
    if not days:
        for part in re.split(r"[,\s]+", lower):
            wd = normalize_weekday(part)
            if wd and wd not in days:
                days.append(wd)

    explicit_week_start: Optional[str] = None
    m = re.search(r"\b(week\s*start(\s*day)?)\b\s*[:=]?\s*([a-zA-Z]+)", lower)
    if m:
        explicit_week_start = m.group(4)

    wsd: Optional[str] = None
    if explicit_week_start:
        wd = normalize_weekday(explicit_week_start)
        if wd:
            wsd = wd
    if wsd is None and days:
        wsd = days[0]

    return Step3Extract(
        work_days=[d for d in days],
        week_start_day=wsd,
        cancel=cancel,
        restart=restart,
    )


def _heuristic_step4(text: str) -> Step4Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    if "all office" in lower or "no remote" in lower or "none remote" in lower or "office only" in lower:
        return Step4Extract(answered=True, all_office=True, cancel=cancel, restart=restart)

    if "all remote" in lower or "remote only" in lower:
        return Step4Extract(answered=True, all_remote=True, cancel=cancel, restart=restart)

    remote_days = extract_weekdays(lower)
    answered = True if remote_days else None
    return Step4Extract(answered=answered, remote_days=[d for d in remote_days], cancel=cancel, restart=restart)


def _heuristic_step5(text: str) -> Step5Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    late = None
    m = re.search(r"(clock\s*in\s*buffer|late\s*(buffer)?)\s*[:=]?\s*(\d{1,3})", lower)
    if m:
        late = int(m.group(3))

    early = None
    m = re.search(r"(early\s*clock\s*in\s*buffer|early\s*(buffer)?)\s*[:=]?\s*(\d{1,3})", lower)
    if m:
        early = int(m.group(3))

    auto = None
    if "auto" in lower and "clock" in lower and "out" in lower:
        auto = parse_time_hhmm(lower)

    answered = True if any(v is not None for v in [late, early, auto]) else None

    return Step5Extract(
        answered=answered,
        clock_in_late_minutes=late,
        early_clock_in_minutes=early,
        auto_clock_out_time=auto,
        cancel=cancel,
        restart=restart,
    )


def _heuristic_step6(text: str) -> Step6Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    dur = parse_minutes(lower)
    btype = parse_break_type(lower)
    st = parse_time_hhmm(lower)
    return Step6Extract(duration_minutes=dur, break_type=btype, start_time=st, cancel=cancel, restart=restart)


def _heuristic_step7(text: str) -> Step7Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower
    return Step7Extract(is_default=parse_bool_from_text(lower), cancel=cancel, restart=restart)


def _heuristic_step8(text: str) -> Step8Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower
    return Step8Extract(periodic_attendance=parse_bool_from_text(lower), cancel=cancel, restart=restart)

