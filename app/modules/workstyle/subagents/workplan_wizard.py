from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from app.llm.service import LLMService
from app.memory.manager import is_affirmative, is_negative
from app.memory.merge import deep_merge
from app.memory.wizard import WizardState, ensure_wizard, get_wizard, set_wizard
from app.memory.wizard_engine import StepDef, WizardDefinition, advance_until_blocked, step_missing


Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DayMode = Literal["remote", "office"]
BreakType = Literal["paid", "unpaid"]


WIZARD_SCENARIO = "workplan.create"


_WEEKDAY_ALIASES: Dict[str, Weekday] = {
    "monday": "mon",
    "mon": "mon",
    "tuesday": "tue",
    "tue": "tue",
    "tues": "tue",
    "wednesday": "wed",
    "wed": "wed",
    "thursday": "thu",
    "thu": "thu",
    "thur": "thu",
    "thurs": "thu",
    "friday": "fri",
    "fri": "fri",
    "saturday": "sat",
    "sat": "sat",
    "sunday": "sun",
    "sun": "sun",
}

_WEEKDAY_FULL: Dict[Weekday, str] = {
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
    "sat": "Saturday",
    "sun": "Sunday",
}


def normalize_weekday(text: str) -> Optional[Weekday]:
    t = (text or "").strip().lower()
    return _WEEKDAY_ALIASES.get(t)


def extract_weekdays(text: str) -> List[Weekday]:
    t = (text or "").lower()
    found: List[Weekday] = []
    # simple token scan
    for token in re.findall(r"[a-zA-Z]+", t):
        wd = normalize_weekday(token)
        if wd and wd not in found:
            found.append(wd)
    # also capture full names separated by commas
    for k, v in _WEEKDAY_ALIASES.items():
        if k in t and v not in found:
            found.append(v)
    return found


def parse_bool_from_text(text: str) -> Optional[bool]:
    if is_affirmative(text):
        return True
    if is_negative(text):
        return False
    t = (text or "").strip().lower()
    if t in {"true", "on", "enabled", "enable"}:
        return True
    if t in {"false", "off", "disabled", "disable"}:
        return False
    return None


def parse_time_hhmm(text: str) -> Optional[str]:
    """Parse a time and return HH:MM (24h)."""
    t = (text or "").lower().strip()

    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", t)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2))
        return f"{hh:02d}:{mm:02d}"

    m = re.search(r"\b([1-9]|1[0-2])\s*(am|pm)\b", t)
    if m:
        hh = int(m.group(1))
        ampm = m.group(2)
        if ampm == "pm" and hh != 12:
            hh += 12
        if ampm == "am" and hh == 12:
            hh = 0
        return f"{hh:02d}:00"

    return None


def parse_minutes(text: str) -> Optional[int]:
    t = (text or "").lower()
    m = re.search(r"\b(\d{1,3})\s*(min|mins|minute|minutes)\b", t)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(\d{1,2})\s*(h|hr|hrs|hour|hours)\b", t)
    if m:
        return int(m.group(1)) * 60
    return None


class BreakRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    break_type: BreakType
    duration_minutes: Optional[int] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None

    @classmethod
    def from_text(cls, text: str) -> Optional["BreakRule"]:
        t = (text or "").lower()
        btype: Optional[BreakType] = None
        if "paid" in t:
            btype = "paid"
        if "unpaid" in t:
            btype = "unpaid"
        if btype is None:
            return None

        dur = parse_minutes(t)
        if dur:
            return cls(break_type=btype, duration_minutes=dur)

        # time range: 13:00-14:00
        m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\s*[-to]+\s*([01]?\d|2[0-3]):([0-5]\d)\b", t)
        if m:
            start = f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
            end = f"{int(m.group(3)):02d}:{int(m.group(4)):02d}"
            return cls(break_type=btype, start_time=start, end_time=end)

        return cls(break_type=btype)


class Step1Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    office_name: Optional[str] = None
    cancel: bool = False
    restart: bool = False

class Step2Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workplan_name: Optional[str] = None
    cancel: bool = False
    restart: bool = False

class Step3Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    week_start_day: Optional[str] = None
    work_days: List[str] = Field(default_factory=list)
    cancel: bool = False
    restart: bool = False


class Step4Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answered: Optional[bool] = None
    skip: bool = False
    clock_in_late_minutes: Optional[int] = None
    early_clock_in_minutes: Optional[int] = None
    auto_clock_out_time: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step5Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answered: Optional[bool] = None
    no_breaks: bool = False
    breaks: List[BreakRule] = Field(default_factory=list)
    cancel: bool = False
    restart: bool = False


class Step6Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answered: Optional[bool] = None
    all_days_mode: Optional[DayMode] = None

    # NOTE:
    # OpenAI "Responses.parse" enforces a stricter JSON schema subset.
    # Dict[str, Literal[...]] is converted by Pydantic into an object with
    # `additionalProperties`, which can cause schema validation failures in
    # structured output mode. We therefore represent per-day modes as a list
    # of entries and convert it to our internal dict in the draft patch.
    day_mode_entries: List["DayModeEntry"] = Field(default_factory=list)
    cancel: bool = False
    restart: bool = False


class DayModeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day: str
    mode: DayMode


# Resolve forward refs (Pydantic v2) for Step5Extract.day_mode_entries.
Step6Extract.model_rebuild()


class Step7Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_default: Optional[bool] = None
    cancel: bool = False
    restart: bool = False


class Step8Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    periodic_attendance: Optional[bool] = None
    cancel: bool = False
    restart: bool = False


def workplan_wizard_definition() -> WizardDefinition:
    def validate_step5(draft: Dict[str, Any]) -> List[str]:
        work_days = draft.get("work_days") or []
        modes = ((draft.get("day_modes") or {}).get("modes")) or {}
        missing: List[str] = []
        for d in work_days:
            if d not in modes:
                missing.append(f"day_modes.modes.{d}")
        return missing

    def validate_breaks(draft: Dict[str, Any]) -> List[str]:
        bs = (draft.get("break_settings") or {})
        if not bs.get("answered"):
            return ["break_settings.answered"]
        rules = bs.get("breaks") or []
        missing: List[str] = []
        for i, r in enumerate(rules):
            if not isinstance(r, dict):
                missing.append(f"break_settings.breaks[{i}]")
                continue
            if r.get("break_type") not in ("paid", "unpaid"):
                missing.append(f"break_settings.breaks[{i}].break_type")
            has_dur = r.get("duration_minutes") is not None
            has_rng = bool(r.get("start_time")) and bool(r.get("end_time"))
            if not (has_dur or has_rng):
                # allow a break type without duration/range only if user explicitly wants "no breaks"
                missing.append(f"break_settings.breaks[{i}].duration_or_range")
        return missing

    steps = [
        StepDef(step=1, name="Office selection", required_slots=["office_name"]),
        StepDef(step=2, name="Workplan name", required_slots=["workplan_name"]),
        StepDef(step=3, name="Week start and working days", required_slots=["week_start_day", "work_days"]),
        StepDef(step=4, name="Attendance buffers", required_slots=["attendance_buffers.answered"]),
        StepDef(step=5, name="Break settings", required_slots=[], validator=validate_breaks),
        StepDef(step=6, name="Remote vs office per day", required_slots=["day_modes.answered"], validator=validate_step5),
        StepDef(step=7, name="Default workplan", required_slots=["is_default"]),
        StepDef(step=8, name="Periodic attendance", required_slots=["periodic_attendance"]),
    ]

    return WizardDefinition(scenario=WIZARD_SCENARIO, steps=steps)


def ensure_workplan_wizard(memory: Dict[str, Any]) -> Tuple[Dict[str, Any], WizardState]:
    memory = ensure_wizard(memory, scenario=WIZARD_SCENARIO)
    wiz = get_wizard(memory)
    assert wiz is not None
    if wiz.status == "not_started":
        wiz.status = "in_progress"
    return memory, wiz


def _llm_extract(
    llm: LLMService,
    *,
    system_prompt: str,
    user_text: str,
    model: type[BaseModel],
) -> Optional[BaseModel]:
    llm_res, obj = llm.infer_structured(
        system_prompt=system_prompt,
        user_prompt=f"User text: {user_text}",
        output_model=model,
    )
    return obj


def _heuristic_step1(text: str) -> Step1Extract:
    t = (text or "").strip()
    lower = t.lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    office_name: Optional[str] = None
    m = re.search(r"\boffice\b\s*[:=]?\s*([\w\-\s]{2,})", t, flags=re.IGNORECASE)
    if m:
        office_name = m.group(1).strip().strip(". ")

    # If user provided a quoted string, treat it as the office name.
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

    # Prefer quoted name
    quoted = re.findall(r"\"([^\"]+)\"|'([^']+)'", t)
    flat = [a or b for a, b in quoted]
    if flat:
        return Step2Extract(workplan_name=flat[0].strip(), cancel=cancel, restart=restart)

    # Explicit patterns: "workplan name: X", "name: X"
    m = re.search(r"\b(workplan\s*name|plan\s*name|name)\b\s*[:=]?\s*(.+)$", t, flags=re.IGNORECASE)
    if m:
        name = (m.group(2) or "").strip().strip(". ")
        return Step2Extract(workplan_name=name or None, cancel=cancel, restart=restart)

    # Conservative fallback: short non-question text can be treated as a name
    if 2 <= len(t) <= 60 and "?" not in t:
        return Step2Extract(workplan_name=t.strip().strip(". "), cancel=cancel, restart=restart)

    return Step2Extract(workplan_name=None, cancel=cancel, restart=restart)


def _heuristic_step3(text: str) -> Step3Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    # week start
    week_start: Optional[str] = None
    m = re.search(r"week\s*start\s*(day)?\s*[:=]?\s*([a-zA-Z]+)", lower)
    if m:
        week_start = m.group(2)

    days = extract_weekdays(lower)

    return Step3Extract(week_start_day=week_start, work_days=[d for d in days], cancel=cancel, restart=restart)


def _heuristic_step4(text: str) -> Step4Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    if "skip" in lower or "no buffer" in lower or "no buffers" in lower:
        return Step4Extract(answered=True, skip=True, cancel=cancel, restart=restart)

    late = None
    m = re.search(r"late\s*(buffer)?\s*[:=]?\s*(\d{1,3})", lower)
    if m:
        late = int(m.group(2))

    early = None
    m = re.search(r"early\s*(buffer)?\s*[:=]?\s*(\d{1,3})", lower)
    if m:
        early = int(m.group(2))

    auto = None
    if "auto" in lower and "clock" in lower and "out" in lower:
        auto = parse_time_hhmm(lower)

    answered = True if any(v is not None for v in [late, early, auto]) else None

    return Step4Extract(
        answered=answered,
        clock_in_late_minutes=late,
        early_clock_in_minutes=early,
        auto_clock_out_time=auto,
        cancel=cancel,
        restart=restart,
    )


def _heuristic_step5(text: str) -> Step5Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    if "no breaks" in lower or "skip" in lower:
        return Step5Extract(answered=True, no_breaks=True, breaks=[], cancel=cancel, restart=restart)

    rules: List[BreakRule] = []
    # Support multiple rules split by ";" or newlines
    for chunk in re.split(r"[;\n]", text or ""):
        rule = BreakRule.from_text(chunk)
        if rule:
            rules.append(rule)

    answered = True if rules else None
    return Step5Extract(answered=answered, breaks=rules, cancel=cancel, restart=restart)


def _heuristic_step6(text: str) -> Step6Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    if "all remote" in lower:
        return Step6Extract(answered=True, all_days_mode="remote", cancel=cancel, restart=restart)
    if "all office" in lower or "all on-site" in lower:
        return Step6Extract(answered=True, all_days_mode="office", cancel=cancel, restart=restart)

    entries: List[DayModeEntry] = []
    for wd in extract_weekdays(lower):
        # look around the weekday token
        if re.search(rf"{_WEEKDAY_FULL[wd].lower()}.*remote|{wd}.*remote", lower):
            entries.append(DayModeEntry(day=wd, mode="remote"))
        if re.search(rf"{_WEEKDAY_FULL[wd].lower()}.*office|{wd}.*office", lower):
            entries.append(DayModeEntry(day=wd, mode="office"))

    answered = True if entries else None
    return Step6Extract(answered=answered, day_mode_entries=entries, cancel=cancel, restart=restart)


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

def _step_system_prompt(step: int) -> str:
    if step == 1:
        return (
            "You are extracting Step 1 parameters for a workplan wizard.\n"
            "Step 1 is ONLY office selection.\n"
            "Extract: office_name (string).\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 2:
        return (
            "You are extracting Step 2 parameters for a workplan wizard.\n"
            "Step 2 is ONLY workplan name.\n"
            "Extract: workplan_name (string).\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 3:
        return (
            "You are extracting Step 2 parameters for a workplan wizard.\n"
            "Extract: week_start_day (weekday name), work_days (list of weekday names).\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 4:
        return (
            "You are extracting Step 4 parameters for a workplan wizard.\n"
            "This step is about attendance buffers.\n"
            "Extract: clock_in_late_minutes (int), early_clock_in_minutes (int), auto_clock_out_time (HH:MM 24h).\n"
            "If the user says 'skip' or 'no buffers', set skip=true and answered=true.\n"
            "Otherwise, set answered=true if any value is present.\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 5:
        return (
            "You are extracting Step 5 parameters for a workplan wizard.\n"
            "This step is about break settings.\n"
            "If the user says 'no breaks' or 'skip', set no_breaks=true and answered=true.\n"
            "Otherwise extract a list of breaks. Each break has break_type paid|unpaid and either duration_minutes OR start_time+end_time.\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 6:
        return (
            "You are extracting Step 6 parameters for a workplan wizard.\n"
            "For each working day, the user must specify remote or office.\n"
            "If user says 'all remote' or 'all office', set all_days_mode.\n"
            "Otherwise, extract day_mode_entries as a list of objects: {day: <weekday>, mode: remote|office}.\n"
            "Set answered=true if any mapping is present or all_days_mode is set.\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 7:
        return (
            "You are extracting Step 7 parameters for a workplan wizard.\n"
            "Extract: is_default boolean. Also detect cancel/restart.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 8:
        return (
            "You are extracting Step 8 parameters for a workplan wizard.\n"
            "Extract: periodic_attendance boolean. Also detect cancel/restart.\n"
            "Return ONLY JSON matching the schema."
        )
    return "Return ONLY JSON."


def _extract_for_step(llm: LLMService, step: int, user_text: str) -> Tuple[BaseModel, Dict[str, Any]]:
    """Return (extract_model, draft_patch)."""

    if step == 1:
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(1), user_text=user_text, model=Step1Extract)
        ex = obj if isinstance(obj, Step1Extract) else _heuristic_step1(user_text)
        patch: Dict[str, Any] = {}
        if ex.office_name:
            patch["office_name"] = ex.office_name
        return ex, patch
    
    if step == 2:
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(2), user_text=user_text, model=Step2Extract)
        ex = obj if isinstance(obj, Step2Extract) else _heuristic_step2(user_text)
        patch: Dict[str, Any] = {}
        if ex.workplan_name:
            patch["workplan_name"] = ex.workplan_name
        return ex, patch

    if step == 3:
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(3), user_text=user_text, model=Step3Extract)
        ex = obj if isinstance(obj, Step3Extract) else _heuristic_step3(user_text)
        patch = {}
        if ex.week_start_day:
            wd = normalize_weekday(ex.week_start_day)
            if wd:
                patch["week_start_day"] = wd
        if ex.work_days:
            days: List[Weekday] = []
            for d in ex.work_days:
                wd = normalize_weekday(d)
                if wd and wd not in days:
                    days.append(wd)
            if days:
                patch["work_days"] = days
        return ex, patch

    if step == 4:
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(4), user_text=user_text, model=Step4Extract)
        ex = obj if isinstance(obj, Step4Extract) else _heuristic_step4(user_text)

        lower = (user_text or "").lower()
        skip_intent = any(p in lower for p in ["skip", "no buffer", "no buffers", "no attendance buffer", "no attendance buffers"])

        patch = {"attendance_buffers": {}}
        # Only honor skip if user text clearly indicates it.
        if skip_intent:
            patch["attendance_buffers"]["answered"] = True
        if ex.clock_in_late_minutes is not None:
            patch["attendance_buffers"]["clock_in_late_minutes"] = int(ex.clock_in_late_minutes)
        if ex.early_clock_in_minutes is not None:
            patch["attendance_buffers"]["early_clock_in_minutes"] = int(ex.early_clock_in_minutes)
        if ex.auto_clock_out_time:
            tm = parse_time_hhmm(ex.auto_clock_out_time) or ex.auto_clock_out_time
            patch["attendance_buffers"]["auto_clock_out_time"] = tm

        # If user provided any buffer value, mark answered.
        if any(k in patch["attendance_buffers"] for k in ["clock_in_late_minutes", "early_clock_in_minutes", "auto_clock_out_time"]):
            patch["attendance_buffers"]["answered"] = True

        return ex, patch

    if step == 5:
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(5), user_text=user_text, model=Step5Extract)
        ex = obj if isinstance(obj, Step5Extract) else _heuristic_step5(user_text)

        lower = (user_text or "").lower().strip()
        no_breaks_intent = (
            "no breaks" in lower
            or lower == "skip"
            or "skip breaks" in lower
            or "without breaks" in lower
        )

        bs: Dict[str, Any] = {"answered": False, "breaks": []}
        # Only honor no_breaks if user text clearly indicates it.
        if no_breaks_intent:
            bs["answered"] = True
            bs["breaks"] = []
        elif ex.breaks:
            bs["answered"] = True
            bs["breaks"] = [b.model_dump() for b in ex.breaks]

        return ex, {"break_settings": bs}

    if step == 6:
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(6), user_text=user_text, model=Step6Extract)
        ex = obj if isinstance(obj, Step6Extract) else _heuristic_step6(user_text)

        lower = (user_text or "").lower()
        modes: Dict[str, Any] = {"answered": False, "modes": {}}

        # Apply "all days" if user clearly said so (do not trust model booleans here).
        if "all remote" in lower:
            modes["answered"] = True
            modes["all_days_mode"] = "remote"
        elif "all office" in lower or "all on-site" in lower:
            modes["answered"] = True
            modes["all_days_mode"] = "office"

        # Filter entries to days that actually appear in the user text.
        explicit_days = set(extract_weekdays(lower))
        if ex.day_mode_entries:
            for entry in ex.day_mode_entries:
                wd = normalize_weekday(entry.day)
                if wd and (not explicit_days or wd in explicit_days):
                    modes["modes"][wd] = entry.mode
            if modes["modes"]:
                modes["answered"] = True

        return ex, {"day_modes": modes}

    if step == 7:
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(7), user_text=user_text, model=Step7Extract)
        ex = obj if isinstance(obj, Step7Extract) else _heuristic_step7(user_text)
        patch = {}
        b = parse_bool_from_text(user_text)
        if b is not None:
            patch["is_default"] = b
        return ex, patch

    obj = _llm_extract(llm, system_prompt=_step_system_prompt(8), user_text=user_text, model=Step8Extract)
    ex = obj if isinstance(obj, Step8Extract) else _heuristic_step8(user_text)
    patch = {}
    b = parse_bool_from_text(user_text)
    if b is not None:
        patch["periodic_attendance"] = b
    return ex, patch


def _apply_day_modes_all_days(wizard: WizardState) -> None:
    dm = (wizard.draft.get("day_modes") or {})
    if dm.get("all_days_mode") and (wizard.draft.get("work_days") or []):
        mode = dm.get("all_days_mode")
        modes = dm.get("modes") or {}
        for d in wizard.draft.get("work_days") or []:
            if d not in modes:
                modes[d] = mode
        dm["modes"] = modes
        dm["answered"] = True
        wizard.draft["day_modes"] = dm


def apply_user_text(llm: LLMService, *, wizard: WizardState, user_text: str) -> WizardState:
    """
    Apply the user's message to the CURRENT wizard step only.

    Rationale:
    - Prevent the same message from being reused to fill subsequent steps,
      which can cause step skipping (e.g., office name being interpreted as workplan name).
    """
    definition = workplan_wizard_definition()

    if wizard.status not in {"in_progress", "not_started"}:
        return wizard

    ex, patch = _extract_for_step(llm, wizard.step, user_text)

    # Global restart/cancel
    if getattr(ex, "cancel", False) is True:
        wizard.status = "cancelled"
        return wizard
    if getattr(ex, "restart", False) is True:
        wizard.step = 1
        wizard.status = "in_progress"
        wizard.draft = {}
        return wizard  # do not consume the same message after restart

    if patch:
        wizard.draft = deep_merge(wizard.draft, patch)

    # Apply derived structures
    _apply_day_modes_all_days(wizard)

    # Advance only based on what was filled for the current step
    wizard = advance_until_blocked(wizard=wizard, definition=definition)

    return wizard



def wizard_prompt(wizard: WizardState) -> str:
    d = wizard.draft
    step = wizard.step

    if wizard.status == "awaiting_confirmation":
        return (
            "Please review the workplan draft below and reply with 'confirm' to create it, or 'no' to cancel.\n\n"
            + summarize_draft(d)
        )

    if step == 1:
        return (
            "Step 1/8 — Office\n"
            "Provide:\n"
            "- Office name\n"
            # "Example: Office: HQ Cairo"
        )

    if step == 2:
        return (
            "Step 2/8 — Workplan name\n"
            "Provide:\n"
            "- Workplan name\n\n"
            # "Example: Standard 9-5"
        )

    if step == 3:
        return (
            "Step 3/8 — Week start day and working days\n"
            "Provide:\n"
            "- Week start day (e.g., Saturday)\n"
            "- Working days (at least one), e.g., Sat Sun Mon Tue Wed\n\n"
            "Example: Week start: Saturday; Working days: Sun Mon Tue Wed Thu"
        )

    if step == 4:
        return (
            "Step 4/8 — Attendance buffers (optional)\n"
            "You can provide any of the following, or reply 'skip':\n"
            "- Clock-in late buffer (minutes)\n"
            "- Early clock-in buffer (minutes)\n"
            "- Auto clock-out time (HH:MM)\n\n"
            "Example: Late buffer 10, Early buffer 15, Auto clock-out 18:00"
        )

    if step == 5:
        return (
            "Step 5/8 — Break settings\n"
            "Reply with either 'no breaks' OR provide break rules.\n"
            "Each break must specify: paid/unpaid AND either duration or time range.\n\n"
            "Examples:\n"
            "- Paid 30 minutes\n"
            "- Unpaid 13:00-14:00"
        )

    if step == 6:
        work_days = d.get("work_days") or []
        days_txt = ", ".join(_WEEKDAY_FULL.get(x, x) for x in work_days) if work_days else "(no working days set yet)"
        return (
            "Step 6/8 — Remote vs office per working day\n"
            f"Working days: {days_txt}\n\n"
            "Provide either:\n"
            "- 'all office' / 'all remote'\n"
            "OR\n"
            "- Per-day mapping, e.g. Mon office; Tue remote; Wed office"
        )

    if step == 7:
        return (
            "Step 7/8 — Default workplan\n"
            "Should this workplan be the default? Reply 'yes' or 'no'."
        )

    return (
        "Step 8/8 — Periodic attendance\n"
        "Enable periodic attendance checking for this workplan? Reply 'yes' or 'no'."
    )


def summarize_draft(draft: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"Office: {draft.get('office_name') or '-'}")
    lines.append(f"Workplan name: {draft.get('workplan_name') or '-'}")

    wsd = draft.get("week_start_day")
    lines.append(f"Week start day: {_WEEKDAY_FULL.get(wsd, wsd) if wsd else '-'}")

    wdays = draft.get("work_days") or []
    lines.append("Working days: " + (", ".join(_WEEKDAY_FULL.get(d, d) for d in wdays) if wdays else "-"))

    ab = draft.get("attendance_buffers") or {}
    if ab.get("answered"):
        lines.append("Attendance buffers:")
        lines.append(f"- Late clock-in buffer (min): {ab.get('clock_in_late_minutes') if ab.get('clock_in_late_minutes') is not None else '-'}")
        lines.append(f"- Early clock-in buffer (min): {ab.get('early_clock_in_minutes') if ab.get('early_clock_in_minutes') is not None else '-'}")
        lines.append(f"- Auto clock-out: {ab.get('auto_clock_out_time') or '-'}")
    else:
        lines.append("Attendance buffers: -")

    bs = draft.get("break_settings") or {}
    if bs.get("answered"):
        rules = bs.get("breaks") or []
        if not rules:
            lines.append("Breaks: none")
        else:
            lines.append("Breaks:")
            for r in rules:
                if not isinstance(r, dict):
                    continue
                btype = r.get("break_type")
                if r.get("duration_minutes") is not None:
                    lines.append(f"- {btype} {r.get('duration_minutes')} min")
                elif r.get("start_time") and r.get("end_time"):
                    lines.append(f"- {btype} {r.get('start_time')}-{r.get('end_time')}")
                else:
                    lines.append(f"- {btype}")
    else:
        lines.append("Breaks: -")

    dm = draft.get("day_modes") or {}
    modes = dm.get("modes") or {}
    if dm.get("answered") and modes:
        lines.append("Day modes:")
        for d in draft.get("work_days") or []:
            lines.append(f"- {_WEEKDAY_FULL.get(d, d)}: {modes.get(d) or '-'}")
    else:
        lines.append("Day modes: -")

    if draft.get("is_default") is not None:
        lines.append(f"Default workplan: {bool(draft.get('is_default'))}")
    else:
        lines.append("Default workplan: -")

    if draft.get("periodic_attendance") is not None:
        lines.append(f"Periodic attendance: {bool(draft.get('periodic_attendance'))}")
    else:
        lines.append("Periodic attendance: -")

    return "\n".join(lines)


def next_prompt_and_missing(wizard: WizardState) -> Tuple[str, List[str]]:
    definition = workplan_wizard_definition()
    st = definition.step_def(wizard.step)
    missing: List[str] = []
    if st and wizard.status in {"in_progress", "not_started"}:
        missing = step_missing(wizard.draft, st)
    return wizard_prompt(wizard), missing


def handle_workplan_wizard(llm: LLMService, *, memory: Dict[str, Any], user_text: str) -> Tuple[Dict[str, Any], WizardState, str, List[str]]:
    memory, wiz = ensure_workplan_wizard(memory)

    # Confirmation step
    if wiz.status == "awaiting_confirmation":
        if is_affirmative(user_text) or (user_text or "").strip().lower() == "confirm":
            wiz.status = "completed"
            memory = set_wizard(memory, wiz)
            return memory, wiz, "Confirmed. Workplan draft accepted and ready to be created.", []
        if is_negative(user_text):
            wiz.status = "cancelled"
            memory = set_wizard(memory, wiz)
            return memory, wiz, "Understood. I cancelled the workplan wizard.", []

        prompt, missing = next_prompt_and_missing(wiz)
        memory = set_wizard(memory, wiz)
        return memory, wiz, prompt, missing

    # Normal flow
    wiz = apply_user_text(llm, wizard=wiz, user_text=user_text)

    # If cancelled during parsing
    if wiz.status == "cancelled":
        memory = set_wizard(memory, wiz)
        return memory, wiz, "Understood. I cancelled the workplan wizard. If you want to start again, say 'create a workplan'.", []

    # If we reached confirmation, include summary
    if wiz.status == "awaiting_confirmation":
        memory = set_wizard(memory, wiz)
        return memory, wiz, wizard_prompt(wiz), []

    prompt, missing = next_prompt_and_missing(wiz)
    memory = set_wizard(memory, wiz)
    return memory, wiz, prompt, missing
