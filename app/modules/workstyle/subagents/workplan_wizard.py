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


class ExplicitMultiExtract(BaseModel):
    """
    Extract multiple fields across steps, ONLY when explicitly labeled in the user text.
    Never infer from unlabeled free text.
    """
    model_config = ConfigDict(extra="forbid")

    # Step 1
    office_name: Optional[str] = None

    # Step 2
    workplan_name: Optional[str] = None

    # Step 3
    week_start_day: Optional[str] = None

    # Step 4
    work_days: List[str] = Field(default_factory=list)

    # Step 5 (optional)
    attendance_none: bool = False
    clock_in_late_minutes: Optional[int] = None
    early_clock_in_minutes: Optional[int] = None
    auto_clock_out_time: Optional[str] = None

    # Step 6 (optional)
    breaks_none: bool = False
    breaks: List[BreakRule] = Field(default_factory=list)

    # Step 7 (optional)
    remote_all_office: bool = False
    remote_all_remote: bool = False
    remote_days: List[str] = Field(default_factory=list)

    # Step 8 (optional)
    is_default: Optional[bool] = None

    # Step 9 (optional)
    periodic_attendance: Optional[bool] = None

    # Global ops (optional; your step extractors already handle these)
    cancel: bool = False
    restart: bool = False


EXPLICIT_MULTI_PROMPT = """
You extract fields for a workplan wizard.

CRITICAL RULE:
- Only extract a field if the user EXPLICITLY labels it in the message.
- Do NOT infer from unlabeled free text.
- If not explicitly labeled, return null/empty for that field.

Accepted labels/examples (case-insensitive):
- office / office name: <value>
- workplan name / plan name: <value>
- week start / week start day: <weekday>
- working days / work days: <list of weekdays>

Attendance buffers (only if explicitly labeled, e.g. "attendance buffers:", "clock in buffer:", "early clock in buffer:", "auto clock out:"):
- If user explicitly says attendance buffers: none / no buffers => attendance_none=true
- clock_in_late_minutes, early_clock_in_minutes, auto_clock_out_time

Breaks (only if explicitly labeled, e.g. "break:", "breaks:", "paid break", "unpaid break"):
- If user explicitly says breaks: none / no breaks => breaks_none=true
- Otherwise parse break rules using paid/unpaid + duration or time range.

Remote vs office (only if explicitly labeled, e.g. "remote:", "remote days:", "all remote", "all office"):
- remote_all_office, remote_all_remote, remote_days (list), no_remote

Other:
- default workplan / default: yes|no
- periodic attendance: yes|no

Return ONLY JSON matching the schema. No extra keys.
""".strip()



def normalize_weekday(text: str) -> Optional[Weekday]:
    t = (text or "").strip().lower()
    return _WEEKDAY_ALIASES.get(t)


def extract_weekdays(text: str) -> List[Weekday]:
    t = (text or "").lower()
    found: List[Weekday] = []
    for token in re.findall(r"[a-zA-Z]+", t):
        wd = normalize_weekday(token)
        if wd and wd not in found:
            found.append(wd)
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

        m = re.search(
            r"\b([01]?\d|2[0-3]):([0-5]\d)\s*[-to]+\s*([01]?\d|2[0-3]):([0-5]\d)\b",
            t,
        )
        if m:
            start = f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
            end = f"{int(m.group(3)):02d}:{int(m.group(4)):02d}"
            return cls(break_type=btype, start_time=start, end_time=end)

        # Type provided but neither duration nor range; keep but validator will enforce completion.
        return cls(break_type=btype)


# ----------------------------
# Step extract models (1..9)
# ----------------------------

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
    cancel: bool = False
    restart: bool = False


class Step4Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    work_days: List[str] = Field(default_factory=list)
    cancel: bool = False
    restart: bool = False


class Step5Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answered: Optional[bool] = None
    clock_in_late_minutes: Optional[int] = None
    early_clock_in_minutes: Optional[int] = None
    auto_clock_out_time: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step6Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answered: Optional[bool] = None
    breaks: List[BreakRule] = Field(default_factory=list)
    cancel: bool = False
    restart: bool = False


class RemoteDayEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: str
    remote: bool


class Step7Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answered: Optional[bool] = None

    # "all office" / "no remote"
    all_office: bool = False

    # "all remote"
    all_remote: bool = False

    # Days explicitly marked as remote (office is default for other working days)
    remote_day_entries: List[RemoteDayEntry] = Field(default_factory=list)

    cancel: bool = False
    restart: bool = False


class Step8Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_default: Optional[bool] = None
    cancel: bool = False
    restart: bool = False


class Step9Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    periodic_attendance: Optional[bool] = None
    cancel: bool = False
    restart: bool = False


# ----------------------------
# Definition + validators
# ----------------------------

class SkipDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skip: bool = False
    rationale: Optional[str] = None


SKIP_INTENT_PROMPT = """
You are detecting if the user wants to skip the current wizard step and use defaults.

Return JSON:
{ "skip": boolean }

Skip is true if user expresses meanings like:
- skip, use default, keep default, no need, leave it, not needed, same as default, ignore, whatever, doesn't matter
Skip is false otherwise.

Return ONLY JSON.
""".strip()


def is_skip_intent(llm: LLMService, text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False

    # quick safe lexical matches
    quick = {
        "skip", "skip it", "skip this", "use default", "use defaults", "default",
        "keep default", "leave default", "not needed", "no need", "ignore", "leave it",
        "doesn't matter", "doesnt matter"
    }
    if t in quick:
        return True

    # LLM decision (avoids brittle deterministic matching)
    obj = _llm_extract(
        llm,
        system_prompt=SKIP_INTENT_PROMPT,
        user_text=text,
        model=SkipDecision,
    )
    if isinstance(obj, SkipDecision):
        return bool(obj.skip)

    return False


def workplan_wizard_definition() -> WizardDefinition:
    def validate_work_days(draft: Dict[str, Any]) -> List[str]:
        days = draft.get("work_days") or []
        if not isinstance(days, list) or len(days) == 0:
            return ["work_days"]
        # Ensure all are valid weekday literals
        for i, d in enumerate(days):
            if d not in _WEEKDAY_FULL:
                return [f"work_days[{i}]"]
        return []

    def validate_breaks(draft: Dict[str, Any]) -> List[str]:
        bs = (draft.get("break_settings") or {})
        if not bs.get("answered"):
            return ["break_settings.answered"]

        rules = bs.get("breaks") or []
        if not rules:
            return []  # default "no breaks" is valid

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
                missing.append(f"break_settings.breaks[{i}].duration_or_range")
        return missing

    def validate_day_modes(draft: Dict[str, Any]) -> List[str]:
        work_days = draft.get("work_days") or []
        dm = (draft.get("day_modes") or {})
        if not dm.get("answered"):
            return ["day_modes.answered"]
        modes = (dm.get("modes") or {})
        missing: List[str] = []
        for d in work_days:
            if d not in modes:
                missing.append(f"day_modes.modes.{d}")
            elif modes[d] not in ("office", "remote"):
                missing.append(f"day_modes.modes.{d}")
        return missing

    def validate_week_start(draft: Dict[str, Any]) -> List[str]:
        wsd = draft.get("week_start_day")
        if wsd not in _WEEKDAY_FULL:
            return ["week_start_day"]
        return []

    steps = [
        StepDef(step=1, name="Office selection", required_slots=["office_name"]),
        StepDef(step=2, name="Workplan name", required_slots=["workplan_name"]),
        StepDef(step=3, name="Week start day", required_slots=["week_start_day"], validator=validate_week_start),
        StepDef(step=4, name="Work days", required_slots=["work_days"], validator=validate_work_days),
        StepDef(step=5, name="Attendance buffers", required_slots=["attendance_buffers.answered"]),
        StepDef(step=6, name="Break settings", required_slots=["break_settings.answered"], validator=validate_breaks),
        StepDef(step=7, name="Remote vs office", required_slots=["day_modes.answered"], validator=validate_day_modes),
        StepDef(step=8, name="Default workplan", required_slots=["is_default"]),
        StepDef(step=9, name="Periodic attendance", required_slots=["periodic_attendance"]),
    ]

    return WizardDefinition(scenario=WIZARD_SCENARIO, steps=steps)


def ensure_workplan_wizard(memory: Dict[str, Any]) -> Tuple[Dict[str, Any], WizardState]:
    memory = ensure_wizard(memory, scenario=WIZARD_SCENARIO)
    wiz = get_wizard(memory)
    assert wiz is not None
    if wiz.status == "not_started":
        wiz.status = "in_progress"
    return memory, wiz


# ----------------------------
# LLM + heuristics
# ----------------------------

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


def _explicit_multi_patch(llm: LLMService, *, user_text: str, draft: Dict[str, Any]) -> Tuple[ExplicitMultiExtract, Dict[str, Any]]:
    obj = _llm_extract(
        llm,
        system_prompt=EXPLICIT_MULTI_PROMPT,
        user_text=user_text,
        model=ExplicitMultiExtract,
    )
    ex = obj if isinstance(obj, ExplicitMultiExtract) else ExplicitMultiExtract()

    patch: Dict[str, Any] = {}

    # Step 1
    if ex.office_name:
        patch["office_name"] = ex.office_name.strip()

    # Step 2 — ONLY if explicitly labeled (prompt enforces that)
    if ex.workplan_name:
        patch["workplan_name"] = ex.workplan_name.strip()

    # Step 3
    if ex.week_start_day:
        wd = normalize_weekday(ex.week_start_day)
        if wd:
            patch["week_start_day"] = wd

    # Step 4
    if ex.work_days:
        days: List[Weekday] = []
        for d in ex.work_days:
            wd = normalize_weekday(d)
            if wd and wd not in days:
                days.append(wd)
        if days:
            patch["work_days"] = days

    # Step 5 (optional) — only if explicitly labeled
    if ex.attendance_none or any(x is not None for x in [ex.clock_in_late_minutes, ex.early_clock_in_minutes, ex.auto_clock_out_time]):
        ab: Dict[str, Any] = {"answered": True}

        if ex.attendance_none:
            ab["clock_in_late_minutes"] = None
            ab["early_clock_in_minutes"] = None
            # your default:
            ab["auto_clock_out_time"] = "23:59"
        else:
            if ex.clock_in_late_minutes is not None:
                ab["clock_in_late_minutes"] = int(ex.clock_in_late_minutes)
            if ex.early_clock_in_minutes is not None:
                ab["early_clock_in_minutes"] = int(ex.early_clock_in_minutes)
            if ex.auto_clock_out_time:
                ab["auto_clock_out_time"] = parse_time_hhmm(ex.auto_clock_out_time) or ex.auto_clock_out_time
            # ensure default clock out if they set other buffers but omitted clock out
            ab.setdefault("auto_clock_out_time", "23:59")

        patch["attendance_buffers"] = ab

    # Step 6 (optional) — only if explicitly labeled
    if ex.breaks_none or ex.breaks:
        if ex.breaks_none:
            patch["break_settings"] = {"answered": True, "breaks": []}
        else:
            patch["break_settings"] = {"answered": True, "breaks": [b.model_dump() for b in ex.breaks]}

    # Step 7 (optional) — only if explicitly labeled
    # Needs work_days to build full modes map (office default)
    if ex.remote_all_office or ex.remote_all_remote or ex.remote_days:
        # prefer newly extracted work_days, otherwise current draft
        work_days: List[Weekday] = patch.get("work_days") or (draft.get("work_days") or [])
        if work_days:
            modes_map: Dict[Weekday, DayMode] = {d: "office" for d in work_days}
            if ex.remote_all_remote:
                for d in work_days:
                    modes_map[d] = "remote"
            elif not ex.remote_all_office:
                # specific remote days
                rd: List[Weekday] = []
                for d in ex.remote_days:
                    wd = normalize_weekday(d)
                    if wd and wd not in rd:
                        rd.append(wd)
                for d in rd:
                    if d in modes_map:
                        modes_map[d] = "remote"

            patch["day_modes"] = {"answered": True, "modes": modes_map}

    # Step 8 (optional)
    if ex.is_default is not None:
        patch["is_default"] = bool(ex.is_default)

    # Step 9 (optional)
    if ex.periodic_attendance is not None:
        patch["periodic_attendance"] = bool(ex.periodic_attendance)

    return ex, patch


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
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    m = re.search(r"\b(week\s*start(\s*day)?)\b\s*[:=]?\s*([a-zA-Z]+)", lower)
    if m:
        return Step3Extract(week_start_day=m.group(4), cancel=cancel, restart=restart)

    # If user just wrote a weekday, treat it as week start.
    wds = extract_weekdays(lower)
    if len(wds) == 1:
        return Step3Extract(week_start_day=wds[0], cancel=cancel, restart=restart)

    return Step3Extract(week_start_day=None, cancel=cancel, restart=restart)


def _heuristic_step4(text: str) -> Step4Extract:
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

    return Step4Extract(work_days=[d for d in days], cancel=cancel, restart=restart)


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

    rules: List[BreakRule] = []
    for chunk in re.split(r"[;\n]", text or ""):
        rule = BreakRule.from_text(chunk)
        if rule:
            rules.append(rule)

    answered = True if rules else None
    return Step6Extract(answered=answered, breaks=rules, cancel=cancel, restart=restart)


def _heuristic_step7(text: str) -> Step7Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower

    if "all office" in lower or "no remote" in lower or "none remote" in lower or "office only" in lower:
        return Step7Extract(answered=True, all_office=True, cancel=cancel, restart=restart)

    if "all remote" in lower or "remote only" in lower:
        return Step7Extract(answered=True, all_remote=True, cancel=cancel, restart=restart)

    # interpret listed weekdays as "remote days"
    remote_days = extract_weekdays(lower)
    entries = [RemoteDayEntry(day=d, remote=True) for d in remote_days] if remote_days else []
    answered = True if entries else None
    return Step7Extract(answered=answered, remote_day_entries=entries, cancel=cancel, restart=restart)


def _heuristic_step8(text: str) -> Step8Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower
    return Step8Extract(is_default=parse_bool_from_text(lower), cancel=cancel, restart=restart)


def _heuristic_step9(text: str) -> Step9Extract:
    lower = (text or "").lower()
    cancel = "cancel" in lower or "stop" in lower
    restart = "restart" in lower or "start over" in lower
    return Step9Extract(periodic_attendance=parse_bool_from_text(lower), cancel=cancel, restart=restart)


def _step_system_prompt(step: int) -> str:
    # Strict: return ONLY JSON; do not invent fields.
    if step == 1:
        return (
            "You are extracting Step 1 for a workplan wizard.\n"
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
            "Step 3 is ONLY the week start day.\n"
            "Extract: week_start_day (weekday name).\n"
            "Do NOT extract working days here.\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 4:
        return (
            "You are extracting Step 4 for a workplan wizard.\n"
            "Step 4 is ONLY the working days (at least one).\n"
            "Extract: work_days (list of weekday names).\n"
            "Do NOT extract week_start_day here.\n"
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
            "Step 6 is break settings. The user must provide at least one break rule.\n"
            "Extract breaks as a list. Each break must include:\n"
            "- break_type: paid|unpaid\n"
            "- either duration_minutes OR start_time+end_time\n"
            "Set answered=true only if at least one break rule is present.\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 7:
        return (
            "You are extracting Step 7 for a workplan wizard.\n"
            "Step 7 is remote vs office.\n"
            "Rules:\n"
            "- Office is the default for all working days.\n"
            "- User may set some days as remote.\n"
            "Extract one of:\n"
            "- all_office (true) if user wants no remote days\n"
            "- all_remote (true) if all working days are remote\n"
            "- remote_day_entries: list of {day: <weekday>, remote: true} for specific remote days\n"
            "Set answered=true only if user clearly chose one of the above.\n"
            "Also detect: cancel (boolean), restart (boolean).\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 8:
        return (
            "You are extracting Step 8 for a workplan wizard.\n"
            "Extract: is_default (boolean).\n"
            "Also detect cancel/restart.\n"
            "Return ONLY JSON matching the schema."
        )
    if step == 9:
        return (
            "You are extracting Step 9 for a workplan wizard.\n"
            "Extract: periodic_attendance (boolean).\n"
            "Also detect cancel/restart.\n"
            "Return ONLY JSON matching the schema."
        )
    return "Return ONLY JSON matching the schema."


def _extract_for_step(
    llm: LLMService,
    *,
    step: int,
    user_text: str,
    draft: Dict[str, Any],
) -> Tuple[BaseModel, Dict[str, Any]]:
    if step == 1:
        if is_skip_intent(llm, user_text):
            return Step1Extract(), {} 
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(1), user_text=user_text, model=Step1Extract)
        ex = obj if isinstance(obj, Step1Extract) else _heuristic_step1(user_text)
        patch: Dict[str, Any] = {}
        if ex.office_name:
            patch["office_name"] = ex.office_name
        return ex, patch

    if step == 2:
        if is_skip_intent(llm, user_text):
            return Step2Extract(), {} 
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(2), user_text=user_text, model=Step2Extract)
        ex = obj if isinstance(obj, Step2Extract) else _heuristic_step2(user_text)
        patch: Dict[str, Any] = {}
        if ex.workplan_name:
            patch["workplan_name"] = ex.workplan_name
        return ex, patch

    if step == 3:
        if is_skip_intent(llm, user_text):
            return Step3Extract(), {} 
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(3), user_text=user_text, model=Step3Extract)
        ex = obj if isinstance(obj, Step3Extract) else _heuristic_step3(user_text)
        patch: Dict[str, Any] = {}
        if ex.week_start_day:
            wd = normalize_weekday(ex.week_start_day) or (ex.week_start_day if ex.week_start_day in _WEEKDAY_FULL else None)
            if wd and wd in _WEEKDAY_FULL:
                patch["week_start_day"] = wd
        return ex, patch

    if step == 4:
        if is_skip_intent(llm, user_text):
            return Step4Extract(), {} 
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(4), user_text=user_text, model=Step4Extract)
        ex = obj if isinstance(obj, Step4Extract) else _heuristic_step4(user_text)
        patch: Dict[str, Any] = {}

        days: List[Weekday] = []
        for d in ex.work_days or []:
            wd = normalize_weekday(d)
            if wd and wd not in days:
                days.append(wd)

        if days:
            patch["work_days"] = days
        return ex, patch

    if step == 5:
        if is_skip_intent(llm, user_text):
            return Step5Extract(answered=True), {
                "attendance_buffers": {
                    "answered": True,
                    "clock_in_late_minutes": None,
                    "early_clock_in_minutes": None,
                    "auto_clock_out_time": "23:59",
                }
            }
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(5), user_text=user_text, model=Step5Extract)
        ex = obj if isinstance(obj, Step5Extract) else _heuristic_step5(user_text)

        lower = (user_text or "").lower().strip()
        no_buffers_intent = (
            "no buffer" in lower
            or "no buffers" in lower
            or "no attendance buffer" in lower
            or "no attendance buffers" in lower
            or lower == "skip"
        )

        ab: Dict[str, Any] = {"answered": False}
        if no_buffers_intent:
            ab["answered"] = True

        if ex.clock_in_late_minutes is not None:
            ab["clock_in_late_minutes"] = int(ex.clock_in_late_minutes)
        if ex.early_clock_in_minutes is not None:
            ab["early_clock_in_minutes"] = int(ex.early_clock_in_minutes)
        if ex.auto_clock_out_time:
            tm = parse_time_hhmm(ex.auto_clock_out_time) or ex.auto_clock_out_time
            ab["auto_clock_out_time"] = tm

        # mark answered if any value present
        if any(k in ab for k in ["clock_in_late_minutes", "early_clock_in_minutes", "auto_clock_out_time"]):
            ab["answered"] = True

        return ex, {"attendance_buffers": ab}

    if step == 6:
        if is_skip_intent(llm, user_text):
            return Step6Extract(answered=True), {"break_settings": {"answered": True, "breaks": []}}
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(6), user_text=user_text, model=Step6Extract)
        ex = obj if isinstance(obj, Step6Extract) else _heuristic_step6(user_text)

        bs: Dict[str, Any] = {"answered": False, "breaks": []}

        # Enforce "must supply at least one break rule" by only setting answered if rules exist
        if ex.breaks:
            bs["answered"] = True
            bs["breaks"] = [b.model_dump() for b in ex.breaks]

        return ex, {"break_settings": bs}

    if step == 7:
        if is_skip_intent(llm, user_text):
            work_days = draft.get("work_days") or []
            modes_map = {d: "office" for d in work_days}
            return Step7Extract(answered=True, all_office=True), {
                "day_modes": {"answered": True, "modes": modes_map}
            }
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(7), user_text=user_text, model=Step7Extract)
        ex = obj if isinstance(obj, Step7Extract) else _heuristic_step7(user_text)

        work_days: List[Weekday] = draft.get("work_days") or []
        # If Step 4 not filled yet (shouldn't happen in normal flow), we cannot compute modes.
        if not work_days:
            # Return no patch; validator will keep wizard blocked and prompt user properly.
            return ex, {}

        # Office is default
        modes_map: Dict[Weekday, DayMode] = {d: "office" for d in work_days}

        if ex.all_remote:
            for d in work_days:
                modes_map[d] = "remote"
            patch = {
                "day_modes": {
                    "answered": True,
                    "modes": modes_map,
                }
            }
            return ex, patch

        if ex.all_office:
            # already default office
            patch = {
                "day_modes": {
                    "answered": True,
                    "modes": modes_map,
                }
            }
            return ex, patch

        # Specific remote days
        remote_days: List[Weekday] = []
        for entry in ex.remote_day_entries or []:
            wd = normalize_weekday(entry.day)
            if wd and wd not in remote_days:
                remote_days.append(wd)

        # If user attempted to specify remote days, apply only those that are in work_days
        for d in remote_days:
            if d in modes_map:
                modes_map[d] = "remote"

        # Step requires answered=true only if user clearly made a choice.
        # Here: all_remote/all_office OR at least 1 remote day specified.
        if ex.answered or (len(remote_days) > 0):
            patch = {
                "day_modes": {
                    "answered": True,
                    "modes": modes_map,
                }
            }
            return ex, patch

        # unclear -> no patch, wizard will re-ask step 7
        return ex, {}


    if step == 8:
        if is_skip_intent(llm, user_text):
            return Step8Extract(is_default=False, cancel=False, restart=False), {"is_default": False}
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(8), user_text=user_text, model=Step8Extract)
        ex = obj if isinstance(obj, Step8Extract) else _heuristic_step8(user_text)
        patch: Dict[str, Any] = {}
        b = parse_bool_from_text(user_text)
        if b is not None:
            patch["is_default"] = b
        return ex, patch


    if step == 9:
        if is_skip_intent(llm, user_text):
            return Step9Extract(periodic_attendance=False, cancel=False, restart=False), {"periodic_attendance": False}
    obj = _llm_extract(llm, system_prompt=_step_system_prompt(9), user_text=user_text, model=Step9Extract)
    ex = obj if isinstance(obj, Step9Extract) else _heuristic_step9(user_text)
    patch: Dict[str, Any] = {}
    b = parse_bool_from_text(user_text)
    if b is not None:
        patch["periodic_attendance"] = b
    return ex, patch


def _apply_day_modes_office_default(wizard: WizardState) -> None:
    """
    Step 7 rule:
    - All working days are OFFICE by default.
    - User can override specific days to REMOTE or choose all remote / all office.
    """
    rs = wizard.draft.get("remote_selection") or {}
    if not rs or not rs.get("answered"):
        return

    work_days: List[Weekday] = wizard.draft.get("work_days") or []
    if not work_days:
        return

    modes_map: Dict[Weekday, DayMode] = {d: "office" for d in work_days}

    if rs.get("all_remote"):
        for d in work_days:
            modes_map[d] = "remote"
    elif rs.get("all_office"):
        # already default office
        pass
    else:
        remote_days: List[Weekday] = rs.get("remote_days") or []
        for d in remote_days:
            if d in modes_map:
                modes_map[d] = "remote"

    wizard.draft["day_modes"] = {
        "answered": True,
        "modes": modes_map,
    }

    # Remove interim field so draft stays clean
    wizard.draft.pop("remote_selection", None)

def apply_user_text(llm: LLMService, *, wizard: WizardState, user_text: str) -> WizardState:
    """
    Apply the user's message to the wizard.

    Behavior:
    - First: extract any explicitly-labeled fields across ALL steps (safe multi-fill).
    - Second: extract current-step fields (single-step).
    - Then: advance until blocked.
    """
    definition = workplan_wizard_definition()

    if wizard.status not in {"in_progress", "not_started"}:
        return wizard

    # 1) Global explicit multi-fill (safe: explicit labels only)
    multi_ex, multi_patch = _explicit_multi_patch(llm, user_text=user_text, draft=wizard.draft)

    # Allow global cancel/restart if you want (optional; your step extractors already detect these)
    if getattr(multi_ex, "cancel", False) is True:
        wizard.status = "cancelled"
        return wizard
    if getattr(multi_ex, "restart", False) is True:
        wizard.step = 1
        wizard.status = "in_progress"
        wizard.draft = {}
        return wizard

    if multi_patch:
        wizard.draft = deep_merge(wizard.draft, multi_patch)

    # 2) If current step is still missing, apply current-step extraction (single-step)
    st = definition.step_def(wizard.step)
    if st:
        missing_now = step_missing(wizard.draft, st)
        if missing_now:
            ex, patch = _extract_for_step(
                llm,
                step=wizard.step,
                user_text=user_text,
                draft=wizard.draft,
            )

            # Global restart/cancel from step extractor
            if getattr(ex, "cancel", False) is True:
                wizard.status = "cancelled"
                return wizard
            if getattr(ex, "restart", False) is True:
                wizard.step = 1
                wizard.status = "in_progress"
                wizard.draft = {}
                return wizard

            if patch:
                wizard.draft = deep_merge(wizard.draft, patch)

    # 3) Advance — this will skip any steps already satisfied by multi_patch
    wizard = advance_until_blocked(wizard=wizard, definition=definition)
    return wizard

# ----------------------------
# Prompts / summaries
# ----------------------------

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
            "Step 1/9 — Select office\n"
            "Provide the office name.\n"
            "Example: Cairo HQ"
        )

    if step == 2:
        return (
            "Step 2/9 — Workplan name\n"
            "Provide the workplan name.\n"
            "Example: Engineering Standard Plan"
        )

    if step == 3:
        return (
            "Step 3/9 — Week start day\n"
            "Provide the week start day (one weekday).\n"
            "Example: Saturday"
        )

    if step == 4:
        return (
            "Step 4/9 — Working days\n"
            "Provide the working days (at least one weekday).\n"
            "Example: Sun Mon Tue Wed Thu"
        )

    if step == 5:
        return (
            "Step 5/9 — Attendance buffers\n"
            "Provide any of the following (or explicitly say 'no buffers'):\n"
            "- Clock-in buffer (late minutes)\n"
            "- Early clock-in buffer (minutes)\n"
            "- Auto clock-out time (HH:MM)\n\n"
            "Examples:\n"
            "- Clock in buffer: 10\n"
            "- Early clock in buffer: 15\n"
            "- Auto clock out: 18:00\n"
            "- No buffers"
        )

    if step == 6:
        return (
            "Step 6/9 — Break settings\n"
            "You must define at least one break.\n"
            "Each break must have:\n"
            "- Type: paid or unpaid\n"
            "- Either duration OR time range\n\n"
            "Examples:\n"
            "- Paid 30 minutes\n"
            "- Unpaid 13:00-14:00\n"
            "You can provide multiple breaks separated by ';'."
        )

    if step == 7:
        work_days = d.get("work_days") or []
        days_txt = ", ".join(_WEEKDAY_FULL.get(x, x) for x in work_days) if work_days else "(no working days set yet)"
        return (
            "Step 7/9 — Remote vs office\n"
            "By default, all selected working days are OFFICE.\n"
            "If you want remote work, specify which working days are remote.\n\n"
            f"Working days: {days_txt}\n\n"
            "Reply with one of:\n"
            "- 'no remote' (all office)\n"
            "- 'all remote'\n"
            "- list remote days, e.g. 'Remote days: Tue Thu'"
        )

    if step == 8:
        return (
            "Step 8/9 — Default workplan\n"
            "Set this as the default workplan for new employees?\n"
            "Reply 'yes' or 'no'."
        )

    return (
        "Step 9/9 — Periodic attendance\n"
        "Enable periodic attendance?\n"
        "If enabled, employees receive 3 random notifications and must reply to confirm they are working.\n"
        "Reply 'yes' or 'no'."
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
        lines.append(
            f"- Clock-in buffer (late min): {ab.get('clock_in_late_minutes') if ab.get('clock_in_late_minutes') is not None else '-'}"
        )
        lines.append(
            f"- Early clock-in buffer (min): {ab.get('early_clock_in_minutes') if ab.get('early_clock_in_minutes') is not None else '-'}"
        )
        lines.append(f"- Auto clock-out: {ab.get('auto_clock_out_time') or '-'}")
    else:
        lines.append("Attendance buffers: -")

    bs = draft.get("break_settings") or {}
    if bs.get("answered"):
        rules = bs.get("breaks") or []
        if not rules:
            lines.append("Breaks: -")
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
        lines.append("Remote vs office:")
        for d in draft.get("work_days") or []:
            lines.append(f"- {_WEEKDAY_FULL.get(d, d)}: {modes.get(d) or '-'}")
    else:
        lines.append("Remote vs office: -")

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
        # If the validator has additional missing, ensure they appear too (defensive)
        if st.validator:
            extra = st.validator(wizard.draft) or []
            for x in extra:
                if x not in missing:
                    missing.append(x)
    return wizard_prompt(wizard), missing


def handle_workplan_wizard(
    llm: LLMService, *, memory: Dict[str, Any], user_text: str
) -> Tuple[Dict[str, Any], WizardState, str, List[str]]:
    memory, wiz = ensure_workplan_wizard(memory)

    # Confirmation step (final)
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

    if wiz.status == "cancelled":
        memory = set_wizard(memory, wiz)
        return (
            memory,
            wiz,
            "Understood. I cancelled the workplan wizard. If you want to start again, say 'create a workplan'.",
            [],
        )

    # If all required slots are satisfied, switch to final confirmation
    definition = workplan_wizard_definition()
    last_step = max(s.step for s in definition.steps)
    if wiz.status == "in_progress" and wiz.step > last_step:
        wiz.status = "awaiting_confirmation"

    if wiz.status == "awaiting_confirmation":
        memory = set_wizard(memory, wiz)
        return memory, wiz, wizard_prompt(wiz), []

    prompt, missing = next_prompt_and_missing(wiz)
    memory = set_wizard(memory, wiz)
    return memory, wiz, prompt, missing
