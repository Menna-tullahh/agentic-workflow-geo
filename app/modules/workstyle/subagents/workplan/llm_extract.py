

import re
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from app.llm.service import LLMService

from app.modules.workstyle.subagents.workplan.contracts import ExplicitMultiExtract, SkipDecision
from app.modules.workstyle.subagents.workplan.general_prompt import EXPLICIT_MULTI_PROMPT, SKIP_INTENT_PROMPT
from app.modules.workstyle.subagents.workplan.utils import DayMode, Weekday, normalize_weekday, parse_break_type, parse_time_hhmm


# The multi-fill must only take explicitly labeled fields; the LLM sometimes fills a field from another
# field's label ("remote days: Tue, Thu" → work_days), so the labels are also checked in the text itself.
_WORK_DAYS_LABEL = re.compile(r"\b(working|work)\s*days\s*[:=]", re.IGNORECASE)
_DEFAULT_LABEL = re.compile(r"\bdefault(\s*work\s*plan)?\s*[:=]\s*(yes|no)\b", re.IGNORECASE)
_PERIODIC_LABEL = re.compile(r"\bperiodic\s*attendance\s*[:=]\s*(yes|no)\b", re.IGNORECASE)


def _labeled_yes_no(pattern: re.Pattern, user_text: str) -> Optional[bool]:
    m = pattern.search(user_text or "")
    return None if m is None else m.group(m.lastindex).lower() == "yes"


def _llm_extract(
    llm: LLMService,
    *,
    system_prompt: str,
    user_text: str,
    model: type[BaseModel],
) -> Optional[BaseModel]:
    _, obj = llm.infer_structured(
        system_prompt=system_prompt,
        user_prompt=f"User text: {user_text}",
        output_model=model,
    )
    print(obj)
    return obj









def is_skip_intent(llm: LLMService, text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False

    quick = {
        "skip", "skip it", "skip this", "use default", "use defaults", "default",
        "keep default", "leave default", "not needed", "no need", "ignore", "leave it",
        "doesn't matter", "doesnt matter"
    }
    if t in quick:
        return True

    obj = _llm_extract(
        llm,
        system_prompt=SKIP_INTENT_PROMPT,
        user_text=text,
        model=SkipDecision,
    )
    if isinstance(obj, SkipDecision):
        return bool(obj.skip)

    return False




def _explicit_multi_patch(llm: LLMService, *, user_text: str, draft: Dict[str, Any]) -> Tuple[ExplicitMultiExtract, Dict[str, Any]]:
    obj = _llm_extract(
        llm,
        system_prompt=EXPLICIT_MULTI_PROMPT,
        user_text=user_text,
        model=ExplicitMultiExtract,
    )
    ex = obj if isinstance(obj, ExplicitMultiExtract) else ExplicitMultiExtract()

    patch: Dict[str, Any] = {}

    if ex.office_name:
        patch["office_name"] = ex.office_name.strip()

    if ex.workplan_name:
        patch["workplan_name"] = ex.workplan_name.strip()

    # Working days explicitly labeled
    if ex.work_days and _WORK_DAYS_LABEL.search(user_text or ""):
        days: List[Weekday] = []
        for d in ex.work_days:
            wd = normalize_weekday(d)
            if wd and wd not in days:
                days.append(wd)
        if days:
            patch["work_days"] = days
            # derive week start from first working day
            patch["week_start_day"] = days[0]

    # Remote explicitly labeled (only safe if we already have work_days)
    if ex.remote_all_office or ex.remote_all_remote or ex.remote_days:
        work_days: List[Weekday] = patch.get("work_days") or (draft.get("work_days") or [])
        if work_days:
            modes_map: Dict[Weekday, DayMode] = {d: "office" for d in work_days}
            if ex.remote_all_remote:
                for d in work_days:
                    modes_map[d] = "remote"
            elif not ex.remote_all_office:
                rd: List[Weekday] = []
                for d in ex.remote_days:
                    wd = normalize_weekday(d)
                    if wd and wd not in rd:
                        rd.append(wd)
                for d in rd:
                    if d in modes_map:
                        modes_map[d] = "remote"

            patch["day_modes"] = {"answered": True, "modes": modes_map}

    # Attendance buffers explicitly labeled
    if ex.attendance_none or any(x is not None for x in [ex.clock_in_late_minutes, ex.early_clock_in_minutes, ex.auto_clock_out_time]):
        ab: Dict[str, Any] = {"answered": True}

        if ex.attendance_none:
            ab["clock_in_late_minutes"] = None
            ab["early_clock_in_minutes"] = None
            ab["auto_clock_out_time"] = None
        else:
            if ex.clock_in_late_minutes is not None:
                ab["clock_in_late_minutes"] = int(ex.clock_in_late_minutes)
            if ex.early_clock_in_minutes is not None:
                ab["early_clock_in_minutes"] = int(ex.early_clock_in_minutes)
            if ex.auto_clock_out_time:
                ab["auto_clock_out_time"] = parse_time_hhmm(ex.auto_clock_out_time) or ex.auto_clock_out_time
            ab.setdefault("auto_clock_out_time", None)

        patch["attendance_buffers"] = ab

    # Break settings explicitly labeled
    if ex.breaks_none or ex.break_duration_minutes is not None or ex.break_type or ex.break_start_time:
        if ex.breaks_none:
            patch["break_settings"] = {"answered": True, "skipped": True}
        else:
            bs: Dict[str, Any] = {"answered": False, "skipped": False}
            if ex.break_duration_minutes is not None:
                bs["duration_minutes"] = int(ex.break_duration_minutes)
            if ex.break_type:
                bt = parse_break_type(ex.break_type)
                if bt:
                    bs["break_type"] = bt
            if ex.break_start_time:
                tm = parse_time_hhmm(ex.break_start_time) or ex.break_start_time
                bs["start_time"] = tm

            # Mark answered only if:
            # - duration is present AND break_type is present; start_time optional
            if bs.get("duration_minutes") is not None and bs.get("break_type") in ("paid", "unpaid"):
                bs["answered"] = True
            patch["break_settings"] = bs

    # Yes/no fields: read from the label itself; the LLM answer is not trusted for these.
    is_default = _labeled_yes_no(_DEFAULT_LABEL, user_text)
    if is_default is not None:
        patch["is_default"] = is_default

    periodic = _labeled_yes_no(_PERIODIC_LABEL, user_text)
    if periodic is not None:
        patch["periodic_attendance"] = periodic

    return ex, patch


