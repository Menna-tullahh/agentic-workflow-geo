from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field
# from requests import request

import json
from app.llm.service import LLMService
from app.memory.manager import is_affirmative, is_negative
from app.memory.merge import deep_merge
from app.memory.wizard import WizardState, ensure_wizard, get_wizard, set_wizard
from app.memory.wizard_engine import StepDef, WizardDefinition, advance_until_blocked, step_missing
from app.integrations.workplan.office_matching import best_office_match

from app.integrations.workplan.client import WorkplanApiClient
from app.integrations.workplan.payload_builder import build_create_workplan_payload


from difflib import SequenceMatcher

from pydantic import BaseModel, Field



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

def _bearer_token_from_authorization(authorization: str | None) -> str | None:
    auth = (authorization or "").strip()
    return auth.removeprefix("Bearer ").strip() or None


def _create_workplan_from_wizard(
    *,
    draft: dict,
    bearer_token: str | None,
    workplan_api_base_url: str,
) -> dict:
    payload = build_create_workplan_payload(draft)
    client = WorkplanApiClient(
        base_url=workplan_api_base_url,
        client_id="GEMPR_ADMIN_WEB_PORTAL",
        timeout_seconds=10,
        max_retries=3,
    )

    return client.create_workplan(
        payload=payload,
        bearer_token=bearer_token,
    )



# -------------------------
# LLM extraction contracts
# -------------------------

class OfficeIntentExtract(BaseModel):
    """What office the user is referring to (if any)."""
    mentioned_office_name: Optional[str] = Field(
        default=None,
        description="Office name the user is referring to (as text). Null if not provided."
    )


class OfficeConfirmExtract(BaseModel):
    """Whether the user is confirming a suggested office."""
    is_confirm: Optional[bool] = Field(
        default=None,
        description="True if user confirms/accepts suggestion, False if user rejects, null if unclear."
    )


def _norm(s: str) -> str:
    return " ".join((s or "").strip().casefold().split())


def _best_similarity_match(
    query: str,
    offices: List[Dict[str, str]],
    *,
    min_score: float = 0.72,
) -> Tuple[Optional[Dict[str, str]], float]:
    """Returns (best_office_dict, score). If score < min_score -> (None, score)."""
    q = _norm(query)
    if not q or not offices:
        return None, 0.0

    best: Optional[Dict[str, str]] = None
    best_score = 0.0
    for o in offices:
        name = _norm(o.get("name", ""))
        if not name:
            continue
        score = SequenceMatcher(None, q, name).ratio()
        if score > best_score:
            best_score = score
            best = o

    if best is None:
        return None, 0.0
    if best_score < min_score:
        return None, best_score
    return best, best_score


def _ensure_office_selected(
    *,
    draft: Dict[str, Any],
    user_text: str,
    offices: List[Dict[str, str]],
    llm_extract,  # <-- inject YOUR existing LLM JSON extractor here
    min_similarity_score: float = 0.72,
) -> Dict[str, Any]:
    """
    Step-1 office resolver.

    Inputs:
      - draft: wizard draft dict
      - user_text: latest user message
      - offices: list of {"id": "...", "name": "..."} fetched from API
      - llm_extract: callable like: llm_extract(model_cls, system_prompt, user_prompt) -> model_instance
          (Keep this minimal by adapting to your current LLM service in ONE place.)

    Output:
      - updated draft with one of these outcomes:
        A) exact match:
            draft["office_id"], draft["office_name"] set
            confirmation flags cleared
        B) suggestion needs confirmation:
            draft["office_needs_confirmation"] = True
            draft["office_candidate"] = {"id","name","score"}
            (no office_id yet)
        C) no match:
            draft["office_no_match"] = <the requested office string>
            draft["office_options"] = offices (for UI / user selection)
            (no office_id)
    """

     # Always store latest options for the user (helps when "no match" happens)
    draft["office_options"] = offices

 
    # -------------------------
    # If we are waiting for confirmation, interpret yes/no via LLM
    # -------------------------
    if draft.get("office_needs_confirmation") is True and draft.get("office_candidate"):
        cand = draft["office_candidate"]
        sys = (
            "You detect whether the user is confirming an office suggestion.\n"
            "Return is_confirm=true if user accepts (yes/okay/sure/confirm), "
            "false if user rejects (no/not this/another), null if unclear."
        )
        usr = f"Suggested office: {cand.get('name')}\nUser message: {user_text}"
        confirm = llm_extract(OfficeConfirmExtract, sys, usr)
        if not isinstance(confirm, OfficeConfirmExtract):
            return draft

        if confirm.is_confirm is True:
            # accept candidate
            draft["office_id"] = cand["id"]
            draft["office_name"] = cand["name"]
            # clear flags
            draft.pop("office_needs_confirmation", None)
            draft.pop("office_candidate", None)
            draft.pop("office_no_match", None)
            return draft

        if confirm.is_confirm is False:
            # reject candidate: clear candidate, keep user in step 1
            draft.pop("office_needs_confirmation", None)
            draft.pop("office_candidate", None)
            # allow user to choose from list (or type again)
            draft["office_no_match"] = (draft.get("office_name") or "").strip() or None
            draft["office_id"] = None
            draft["office_name"] = None
            return draft

        # unclear: keep waiting for confirmation (no deterministic reply here)
        return draft

    # -------------------------
    # Otherwise, extract intended office name from the message via LLM
    # -------------------------
    sys = (
        "Extract the office name the user is referring to.\n"
        "If the user did not provide an office name, return null."
    )
    office_names = [o.get("name", "") for o in offices if o.get("name")]
    usr = (
        f"Known offices: {office_names}\n\n"
        f"User message: {user_text}\n\n"
        "Return the office name mentioned by the user (as text)."
    )
    intent = llm_extract(OfficeIntentExtract, sys, usr)
    if not isinstance(intent, OfficeIntentExtract):
        return draft
    requested = (intent.mentioned_office_name or "").strip()

    if not requested:
        # No office provided; keep draft unchanged (wizard will re-ask via its normal prompt)
        return draft

    # -------------------------
    # Try exact match (normalized)
    # -------------------------
    req_norm = _norm(requested)
    for o in offices:
        if _norm(o.get("name", "")) == req_norm:
            draft["office_id"] = o["id"]
            draft["office_name"] = o["name"]
            draft.pop("office_needs_confirmation", None)
            draft.pop("office_candidate", None)
            draft.pop("office_no_match", None)
            return draft

    # -------------------------
    # No exact match -> propose best similar (needs confirmation)
    # -------------------------
    best, score = _best_similarity_match(requested, offices, min_score=min_similarity_score)
    if best:
        draft["office_id"] = None
        draft["office_name"] = requested  # keep what user said
        draft["office_needs_confirmation"] = True
        draft["office_candidate"] = {"id": best["id"], "name": best["name"], "score": score}
        draft.pop("office_no_match", None)
        return draft

    # -------------------------
    # No similar match -> expose list for explicit choice
    # -------------------------
    draft["office_id"] = None
    draft["office_name"] = None
    draft["office_no_match"] = requested
    draft.pop("office_needs_confirmation", None)
    draft.pop("office_candidate", None)
    return draft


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

    # Step 3 (Working days + derived week start day)
    work_days: List[str] = Field(default_factory=list)

    # Step 4 (Remote days)
    remote_all_office: bool = False
    remote_all_remote: bool = False
    remote_days: List[str] = Field(default_factory=list)

    # Step 5 (optional)
    attendance_none: bool = False
    clock_in_late_minutes: Optional[int] = None
    early_clock_in_minutes: Optional[int] = None
    auto_clock_out_time: Optional[str] = None

    # Step 6 (optional break settings: duration -> type -> start time)
    breaks_none: bool = False
    break_duration_minutes: Optional[int] = None
    break_type: Optional[str] = None
    break_start_time: Optional[str] = None

    # Step 7 (optional)
    is_default: Optional[bool] = None

    # Step 8 (optional)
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


def normalize_weekday(text: str) -> Optional[Weekday]:
    t = (text or "").strip().lower()
    return _WEEKDAY_ALIASES.get(t)


def extract_weekdays(text: str) -> List[Weekday]:
    """
    Extract weekdays preserving the first-seen order as much as possible.
    """
    t = (text or "").lower()
    found: List[Weekday] = []

    for token in re.findall(r"[a-zA-Z]+", t):
        wd = normalize_weekday(token)
        if wd and wd not in found:
            found.append(wd)

    # Backstop for substrings like "thurs" inside longer tokens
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


def parse_break_type(text: str) -> Optional[BreakType]:
    t = (text or "").lower()
    if "paid" in t:
        return "paid"
    if "unpaid" in t:
        return "unpaid"
    return None


# ----------------------------
# Step extract models (updated flow)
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
    """
    Step 3 = Working days.
    Week start day is derived from the input (first weekday mentioned),
    unless explicitly written as 'week start: <weekday>' in the SAME message.
    """
    model_config = ConfigDict(extra="forbid")
    work_days: List[str] = Field(default_factory=list)
    week_start_day: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step4Extract(BaseModel):
    """
    Step 4 = Remote days (subset of working days).
    Office is default for non-remote working days.
    """
    model_config = ConfigDict(extra="forbid")
    answered: Optional[bool] = None
    all_office: bool = False
    all_remote: bool = False
    remote_days: List[str] = Field(default_factory=list)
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
    """
    Step 6 = Break settings (optional) with 3 substeps:
      1) duration_minutes
      2) break_type (required if duration set)
      3) start_time (optional)
    """
    model_config = ConfigDict(extra="forbid")
    duration_minutes: Optional[int] = None
    break_type: Optional[str] = None
    start_time: Optional[str] = None
    cancel: bool = False
    restart: bool = False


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


# ----------------------------
# Skip intent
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


# ----------------------------
# Wizard Definition + validators
# ----------------------------

def workplan_wizard_definition() -> WizardDefinition:
    def validate_work_days_and_week_start(draft: Dict[str, Any]) -> List[str]:
        days = draft.get("work_days") or []
        if not isinstance(days, list) or len(days) == 0:
            return ["work_days"]

        for i, d in enumerate(days):
            if d not in _WEEKDAY_FULL:
                return [f"work_days[{i}]"]

        wsd = draft.get("week_start_day")
        if wsd not in _WEEKDAY_FULL:
            return ["week_start_day"]

        return []

    def validate_remote_subset(draft: Dict[str, Any]) -> List[str]:
        dm = (draft.get("day_modes") or {})
        if not dm.get("answered"):
            return ["day_modes.answered"]

        work_days: List[Weekday] = draft.get("work_days") or []
        modes = dm.get("modes") or {}
        missing: List[str] = []

        # Ensure every working day has a valid mode
        for d in work_days:
            if d not in modes:
                missing.append(f"day_modes.modes.{d}")
            elif modes[d] not in ("office", "remote"):
                missing.append(f"day_modes.modes.{d}")

        # Ensure no extra days outside work_days
        extras = [k for k in modes.keys() if k not in work_days]
        for x in extras:
            missing.append(f"day_modes.modes.{x}")

        return missing

    def validate_break_settings(draft: Dict[str, Any]) -> List[str]:
        bs = (draft.get("break_settings") or {})
        if not bs.get("answered"):
            return ["break_settings.answered"]

        # optional step: if skipped, it's valid
        if bs.get("skipped") is True:
            return []

        # If user started it, enforce duration -> type, start_time optional
        dur = bs.get("duration_minutes")
        btype = bs.get("break_type")

        if dur is None:
            return ["break_settings.duration_minutes"]
        if btype not in ("paid", "unpaid"):
            return ["break_settings.break_type"]

        # start_time is optional
        return []

    steps = [
        StepDef(step=1, name="Office selection", required_slots=["office_id", "office_name"]),
        StepDef(step=2, name="Workplan name", required_slots=["workplan_name"]),
        # Removed old Step 3. Week start is derived here.
        StepDef(step=3, name="Work days", required_slots=["work_days", "week_start_day"], validator=validate_work_days_and_week_start),
        # Remote step moved to be after work days
        StepDef(step=4, name="Remote days", required_slots=["day_modes.answered"], validator=validate_remote_subset),
        StepDef(step=5, name="Attendance buffers", required_slots=["attendance_buffers.answered"]),
        # Break settings optional, now 3 substeps
        StepDef(step=6, name="Break settings", required_slots=["break_settings.answered"], validator=validate_break_settings),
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


# ----------------------------
# Explicit multi-fill patch (explicit labels ONLY)
# ----------------------------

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
    if ex.work_days:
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

    if ex.is_default is not None:
        patch["is_default"] = bool(ex.is_default)

    if ex.periodic_attendance is not None:
        patch["periodic_attendance"] = bool(ex.periodic_attendance)

    return ex, patch


# ----------------------------
# Heuristic extractors
# ----------------------------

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


# ----------------------------
# Step system prompts
# ----------------------------

def _step_system_prompt(step: int) -> str:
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


# ----------------------------
# Step extraction + patch application
# ----------------------------

def _derive_week_start_from_work_days(days: List[Weekday]) -> Optional[Weekday]:
    return days[0] if days else None


def _current_break_substep(draft: Dict[str, Any]) -> int:
    """
    Returns:
      1 => need duration
      2 => need type (if duration exists)
      3 => optional start time prompt (after type)
      0 => complete or skipped
    """
    bs = draft.get("break_settings") or {}
    if bs.get("answered") is True:
        return 0
    if bs.get("skipped") is True:
        return 0

    dur = bs.get("duration_minutes")
    btype = bs.get("break_type")

    if dur is None:
        return 1
    if btype not in ("paid", "unpaid"):
        return 2
    # start_time optional; we ask once
    return 3


def _extract_for_step(
    llm: LLMService,
    *,
    step: int,
    user_text: str,
    draft: Dict[str, Any],
) -> Tuple[BaseModel, Dict[str, Any]]:
    # Step 1
    if step == 1:
        if is_skip_intent(llm, user_text):
            return Step1Extract(), {}
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(1), user_text=user_text, model=Step1Extract)
        ex = obj if isinstance(obj, Step1Extract) else _heuristic_step1(user_text)
        patch: Dict[str, Any] = {}
        if ex.office_name:
            patch["office_name"] = ex.office_name
        return ex, patch

    # Step 2
    if step == 2:
        if is_skip_intent(llm, user_text):
            return Step2Extract(), {}
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(2), user_text=user_text, model=Step2Extract)
        ex = obj if isinstance(obj, Step2Extract) else _heuristic_step2(user_text)
        patch: Dict[str, Any] = {}
        if ex.workplan_name:
            patch["workplan_name"] = ex.workplan_name
        return ex, patch

    # Step 3 (working days + derive week_start_day)
    if step == 3:
        if is_skip_intent(llm, user_text):
            return Step3Extract(), {}

        obj = _llm_extract(llm, system_prompt=_step_system_prompt(3), user_text=user_text, model=Step3Extract)
        ex = obj if isinstance(obj, Step3Extract) else _heuristic_step3(user_text)

        days: List[Weekday] = []
        for d in ex.work_days or []:
            wd = normalize_weekday(d)
            if wd and wd not in days:
                days.append(wd)

        patch: Dict[str, Any] = {}
        if days:
            patch["work_days"] = days

        # If week_start_day explicitly provided, trust it; else derive from first work day.
        explicit_wsd: Optional[Weekday] = None
        if ex.week_start_day:
            explicit_wsd = normalize_weekday(ex.week_start_day)  # type: ignore[arg-type]

        derived = explicit_wsd or _derive_week_start_from_work_days(days)
        if derived:
            patch["week_start_day"] = derived

        return ex, patch

    # Step 4 (remote days subset of work days)
    if step == 4:
        work_days: List[Weekday] = draft.get("work_days") or []

        if is_skip_intent(llm, user_text):
            modes_map = {d: "office" for d in work_days}
            return Step4Extract(answered=True, all_office=True), {"day_modes": {"answered": True, "modes": modes_map}}

        obj = _llm_extract(llm, system_prompt=_step_system_prompt(4), user_text=user_text, model=Step4Extract)
        ex = obj if isinstance(obj, Step4Extract) else _heuristic_step4(user_text)

        if not work_days:
            return ex, {}

        modes_map: Dict[Weekday, DayMode] = {d: "office" for d in work_days}

        if ex.all_remote:
            for d in work_days:
                modes_map[d] = "remote"
            return ex, {"day_modes": {"answered": True, "modes": modes_map}}

        if ex.all_office:
            return ex, {"day_modes": {"answered": True, "modes": modes_map}}

        # Listed remote days
        remote_days: List[Weekday] = []
        for d in ex.remote_days or []:
            wd = normalize_weekday(d)
            if wd and wd not in remote_days:
                remote_days.append(wd)

        # Apply ONLY if subset; if includes invalid days, we keep patch empty so wizard re-asks with validation message.
        invalid = [d for d in remote_days if d not in work_days]
        if invalid:
            return ex, {}  # validator + prompt will handle messaging

        for d in remote_days:
            modes_map[d] = "remote"

        if ex.answered or remote_days:
            return ex, {"day_modes": {"answered": True, "modes": modes_map}}

        return ex, {}

    # Step 5 (attendance buffers)
    if step == 5:
        if is_skip_intent(llm, user_text):
            return Step5Extract(answered=True), {
                "attendance_buffers": {
                    "answered": True,
                    "clock_in_late_minutes": None,
                    "early_clock_in_minutes": None,
                    "auto_clock_out_time": None,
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

        if any(k in ab for k in ["clock_in_late_minutes", "early_clock_in_minutes", "auto_clock_out_time"]):
            ab["answered"] = True

        # default auto clock out if they set buffers but omitted it
        if ab.get("answered") and "auto_clock_out_time" not in ab:
            ab["auto_clock_out_time"] = None

        return ex, {"attendance_buffers": ab}

    # Step 6 (break settings: duration -> type -> start time)
    if step == 6:
        # full break settings step optional
        if is_skip_intent(llm, user_text) or ("no break" in (user_text or "").lower()) or ("no breaks" in (user_text or "").lower()):
            return Step6Extract(), {"break_settings": {"answered": True, "skipped": True}}

        obj = _llm_extract(llm, system_prompt=_step_system_prompt(6), user_text=user_text, model=Step6Extract)
        ex = obj if isinstance(obj, Step6Extract) else _heuristic_step6(user_text)

        bs: Dict[str, Any] = draft.get("break_settings") or {"answered": False, "skipped": False}

        # Allow the user to provide multiple fields in one message.
        if ex.duration_minutes is not None:
            bs["duration_minutes"] = int(ex.duration_minutes)

        if ex.break_type:
            bt = parse_break_type(ex.break_type)
            if bt:
                bs["break_type"] = bt

        if ex.start_time:
            tm = parse_time_hhmm(ex.start_time) or ex.start_time
            bs["start_time"] = tm

        # Substep completion rules:
        # - If duration is set, break_type becomes required
        # - start_time is optional (we ask once; user can skip)
        sub = _current_break_substep({"break_settings": bs})
        if sub == 0:
            bs["answered"] = True
        elif sub == 3:
            # We allow "skip" to finish without start time
            if is_skip_intent(llm, user_text) or ("skip" in (user_text or "").lower()):
                bs["answered"] = True

        # If duration+type are present, we can mark answered even if start_time missing
        if bs.get("duration_minutes") is not None and bs.get("break_type") in ("paid", "unpaid"):
            # do not force start_time
            if sub != 1 and sub != 2:
                bs["answered"] = True

        return ex, {"break_settings": bs}

    # Step 7 (default)
    if step == 7:
        if is_skip_intent(llm, user_text):
            return Step7Extract(is_default=False, cancel=False, restart=False), {"is_default": False}
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(7), user_text=user_text, model=Step7Extract)
        ex = obj if isinstance(obj, Step7Extract) else _heuristic_step7(user_text)
        patch: Dict[str, Any] = {}
        b = parse_bool_from_text(user_text)
        if b is not None:
            patch["is_default"] = b
        return ex, patch

    # Step 8 (periodic)
    if step == 8:
        if is_skip_intent(llm, user_text):
            return Step8Extract(periodic_attendance=False, cancel=False, restart=False), {"periodic_attendance": False}
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(8), user_text=user_text, model=Step8Extract)
        ex = obj if isinstance(obj, Step8Extract) else _heuristic_step8(user_text)
        patch: Dict[str, Any] = {}
        b = parse_bool_from_text(user_text)
        if b is not None:
            patch["periodic_attendance"] = b
        return ex, patch

    return Step1Extract(), {}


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
            "Step 1/8 — Select office\n"
            "Provide the office name.\n"
            "Example: Cairo HQ"
        )

    if step == 2:
        return (
            "Step 2/8 — Workplan name\n"
            "Provide the workplan name.\n"
            "Example: Engineering Standard Plan"
        )

    if step == 3:
        return (
            "Step 3/8 — Working days\n"
            "Provide the working days (at least one weekday).\n"
            "The week start day will be derived from your input (the first day you mention),\n"
            "unless you explicitly write: week start: <weekday>\n\n"
            "Examples:\n"
            "- Sat Sun Mon Tue Wed\n"
            "- Week start: Saturday; Working days: Sat Sun Mon Tue Wed"
        )

    if step == 4:
        work_days = d.get("work_days") or []
        days_txt = ", ".join(_WEEKDAY_FULL.get(x, x) for x in work_days) if work_days else "(no working days set yet)"
        return (
            "Step 4/8 — Remote days\n"
            "Which of the working days are REMOTE? All other working days will be OFFICE.\n\n"
            f"Working days: {days_txt}\n\n"
            "Reply with one of:\n"
            "- 'no remote' (all office)\n"
            "- 'all remote'\n"
            "- list remote days\n"
            "Important: You must not include days outside the working days."
        )

    if step == 5:
        return (
            "Step 5/8 — Attendance buffers\n"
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
        bs = d.get("break_settings") or {}
        if bs.get("answered") is True or bs.get("skipped") is True:
            # In practice advance_until_blocked should not leave us here, but keep safe.
            return "Step 6/8 — Break settings completed."

        sub = _current_break_substep(d)
        if sub == 1:
            return (
                "Step 6/8 — Break settings (optional)\n"
                "Enter break duration (e.g. '30 minutes' or '1 hour'), or type 'skip' for no breaks."
            )
        if sub == 2:
            return (
                "Step 6/8 — Break settings\n"
                "You entered a break duration. Now enter the break type: 'paid' or 'unpaid'."
            )
        # sub == 3
        return (
            "Step 6/8 — Break settings\n"
            "Optional: enter break start time (e.g. '13:00' or '1pm'), or type 'skip' to continue without a start time."
        )

    if step == 7:
        return (
            "Step 7/8 — Default workplan\n"
            "Set this as the default workplan for new employees?\n"
            "Reply 'yes' or 'no'."
        )

    return (
        "Step 8/8 — Periodic attendance\n"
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

    dm = draft.get("day_modes") or {}
    modes = dm.get("modes") or {}
    if dm.get("answered") and modes:
        lines.append("Remote vs office:")
        for d in wdays:
            lines.append(f"- {_WEEKDAY_FULL.get(d, d)}: {modes.get(d) or '-'}")
    else:
        lines.append("Remote vs office: -")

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
    if bs.get("answered") and bs.get("skipped") is True:
        lines.append("Break: -")
    elif bs.get("answered"):
        dur = bs.get("duration_minutes")
        btype = bs.get("break_type")
        st = bs.get("start_time")
        lines.append("Break:")
        lines.append(f"- Duration: {dur if dur is not None else '-'} min")
        lines.append(f"- Type: {btype or '-'}")
        lines.append(f"- Start time: {st or '-'}")
    else:
        lines.append("Break: -")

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

        if st.validator:
            extra = st.validator(wizard.draft) or []
            for x in extra:
                if x not in missing:
                    missing.append(x)
    return wizard_prompt(wizard), missing


def handle_workplan_wizard(
    llm: LLMService,
    *,
    memory: Dict[str, Any],
    user_text: str,
    authorization: str | None,
    workplan_api_base_url: str | None,
) -> Tuple[Dict[str, Any], WizardState, str, List[str]]:

    memory, wiz = ensure_workplan_wizard(memory)

    # Confirmation step (final)
    if wiz.status == "awaiting_confirmation":
        if is_affirmative(user_text) or user_text.strip().lower() == "confirm":
            try:
                # jwt_claims = getattr(request.state, "jwt_claims", {}) or {}
                auth = (authorization or "").strip()
                token = auth.removeprefix("Bearer ").strip() or None
                
                if not workplan_api_base_url:
                    raise RuntimeError("Missing workplan_api_base_url in orchestrator context")

                result = _create_workplan_from_wizard(
                    draft=wiz.draft,
                    bearer_token=token,
                    workplan_api_base_url=workplan_api_base_url,
                )
                print(result)

                wiz.status = "completed"
                wiz.draft["created_workplan"] = {
                    "id": result.get("id"),
                    "raw_response": result,
                }

                memory = set_wizard(memory, wiz)

                return (
                    memory,
                    wiz,
                    "✅ Workplan created successfully.",
                    [],
                )

            except Exception as exc:
                wiz.status = "in_progress"
                memory = set_wizard(memory, wiz)

                return (
                    memory,
                    wiz,
                    f"Failed to create workplan: {exc}",
                    [],
                )

            # wiz.status = "completed"
            # memory = set_wizard(memory, wiz)
            # return memory, wiz, "Confirmed. Workplan draft accepted and ready to be created.", []
        if is_negative(user_text):
            wiz.status = "cancelled"
            memory = set_wizard(memory, wiz)
            return memory, wiz, "Understood. I cancelled the workplan wizard.", []

        prompt, missing = next_prompt_and_missing(wiz)
        memory = set_wizard(memory, wiz)
        return memory, wiz, prompt, missing

    # Normal flow 
    wiz = apply_user_text(llm, wizard=wiz, user_text=user_text)


    # Step 1 resolver hook
    if wiz.status in {"in_progress", "not_started"} and (
        wiz.step == 1
        or wiz.draft.get("office_needs_confirmation") is True
        or wiz.draft.get("office_no_match")
    ):
        token = _bearer_token_from_authorization(authorization)

        if not workplan_api_base_url:
            memory = set_wizard(memory, wiz)
            return (
                memory,
                wiz,
                "Workplan API base URL is not configured; cannot retrieve offices.",
                ["office_id"],
            )

        try:
            client = WorkplanApiClient(
                base_url=workplan_api_base_url,
                client_id="GEMPR_ADMIN_WEB_PORTAL",
                timeout_seconds=10,
                max_retries=3,
            )
            office_objs = client.list_offices(bearer_token=token)
            office_dicts = [{"id": o.id, "name": o.name} for o in office_objs]

            office_llm_extract = lambda model_cls, system_prompt, user_prompt: _llm_extract(
                llm,
                system_prompt=system_prompt,
                user_text=user_prompt,
                model=model_cls,
            )

            wiz.draft = _ensure_office_selected(
                draft=wiz.draft,
                user_text=user_text,
                offices=office_dicts,
                llm_extract=office_llm_extract,
            )



            # This can unblock step 1
            wiz = advance_until_blocked(wizard=wiz, definition=workplan_wizard_definition())

        except Exception as exc:
            wiz.draft["office_api_error"] = str(exc)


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
