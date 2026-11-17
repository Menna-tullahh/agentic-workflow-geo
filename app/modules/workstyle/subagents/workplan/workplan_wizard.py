from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Tuple

import json
from app.llm.service import LLMService
from app.memory.manager import is_affirmative
from app.memory.merge import deep_merge
from app.memory.wizard import WizardState, ensure_wizard, get_wizard, set_wizard
from app.memory.wizard_engine import StepDef, WizardDefinition, advance_until_blocked, step_missing
from app.integrations.workplan.office_matching import best_office_match

from app.integrations.workplan.client import WorkplanApiClient
from app.integrations.workplan.payload_builder import build_create_workplan_payload

from pydantic import BaseModel

from app.modules.workstyle.subagents.shift.utils import _token_from_authorization
from app.modules.workstyle.subagents.workplan.contracts import Step1Extract, Step2Extract, Step3Extract, Step4Extract, Step5Extract, Step6Extract, Step7Extract, Step8Extract
from app.modules.workstyle.subagents.workplan.edit_process import _clear_step_fields, _llm_parse_edit_request
from app.modules.workstyle.subagents.workplan.heuristic_extractors import _heuristic_step1, _heuristic_step2, _heuristic_step3, _heuristic_step4, _heuristic_step5, _heuristic_step6, _heuristic_step7, _heuristic_step8
from app.modules.workstyle.subagents.workplan.llm_extract import _explicit_multi_patch, _llm_extract, is_skip_intent
from app.modules.workstyle.subagents.workplan.step1.utils import _ensure_office_selected
from app.modules.workstyle.subagents.workplan.steps_prompt import _step_system_prompt
from app.modules.workstyle.subagents.workplan.utils import  _WEEKDAY_FULL, WIZARD_SCENARIO, DayMode, Weekday, _current_break_substep, normalize_weekday, parse_bool_from_text, parse_break_type, parse_time_hhmm, _token_from_authorization
from app.modules.workstyle.subagents.workplan.wizard_request_prompt import wizard_prompt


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

    # if getattr(multi_ex, "cancel", False) is True:
    #     wizard.status = "cancelled"
    #     return wizard
    # if getattr(multi_ex, "restart", False) is True:
    #     wizard.step = 1
    #     wizard.status = "in_progress"
    #     wizard.draft = {}
    #     return wizard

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

            # if getattr(ex, "cancel", False) is True:
            #     wizard.status = "cancelled"
            #     return wizard
            # if getattr(ex, "restart", False) is True:
            #     wizard.step = 1
            #     wizard.status = "in_progress"
            #     wizard.draft = {}
            #     return wizard

            if patch:
                wizard.draft = deep_merge(wizard.draft, patch)

    # 3) Advance — this will skip any steps already satisfied by multi_patch
    wizard = advance_until_blocked(wizard=wizard, definition=definition)
    return wizard








# ----------------------------
# Step extraction + patch application
# ----------------------------

def _derive_week_start_from_work_days(days: List[Weekday]) -> Optional[Weekday]:
    return days[0] if days else None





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
        # A clear yes/no first: the skip check (LLM) reads a bare "yes" as "skip".
        b = parse_bool_from_text(user_text)
        if b is not None:
            return Step7Extract(is_default=b), {"is_default": b}
        if is_skip_intent(llm, user_text):
            return Step7Extract(is_default=False), {"is_default": False}
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(7), user_text=user_text, model=Step7Extract)
        ex = obj if isinstance(obj, Step7Extract) else _heuristic_step7(user_text)
        patch: Dict[str, Any] = {}
        b = parse_bool_from_text(user_text)
        if b is not None:
            patch["is_default"] = b
        return ex, patch

    # Step 8 (periodic)
    if step == 8:
        # A clear yes/no first: the skip check (LLM) reads a bare "yes" as "skip".
        b = parse_bool_from_text(user_text)
        if b is not None:
            return Step8Extract(periodic_attendance=b), {"periodic_attendance": b}
        if is_skip_intent(llm, user_text):
            return Step8Extract(periodic_attendance=False), {"periodic_attendance": False}
        obj = _llm_extract(llm, system_prompt=_step_system_prompt(8), user_text=user_text, model=Step8Extract)
        ex = obj if isinstance(obj, Step8Extract) else _heuristic_step8(user_text)
        patch: Dict[str, Any] = {}
        b = parse_bool_from_text(user_text)
        if b is not None:
            patch["periodic_attendance"] = b
        return ex, patch

    return Step1Extract(), {}



# ----------------------------
# Prompts / summaries
# ----------------------------



def handle_workplan_wizard(
    llm: LLMService,
    *,
    memory: Dict[str, Any],
    user_text: str,
    authorization: str | None,
    workplan_api_base_url: str | None,
) -> Tuple[Dict[str, Any], WizardState, str, List[str]]:

    memory, wiz = ensure_workplan_wizard(memory)

    edit_llm_extract = lambda model_cls, system_prompt, user_prompt: _llm_extract(
        llm,
        system_prompt=system_prompt,
        user_text=user_prompt,
        model=model_cls,
    )

    edit = _llm_parse_edit_request(
        llm_extract=edit_llm_extract,
        user_text=user_text,
        current_step=wiz.step,
    )

    if edit:
        target_step, remainder = edit

        wiz.status = "in_progress"
        wiz.step = target_step
        _clear_step_fields(wiz.draft, target_step)

        memory = set_wizard(memory, wiz)

        # If user didn't include replacement value, prompt that step immediately
        if not remainder:
            prompt = wizard_prompt(wiz)
            definition = workplan_wizard_definition()
            st = definition.step_def(wiz.step)
            missing = step_missing(wiz.draft, st) if st else []
            return memory, wiz, prompt, missing

        # If they included a new value, treat it as the "user_text" for that step
        user_text = remainder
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
                    "Workplan created successfully.",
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
        # if is_negative(user_text):
        #     wiz.status = "cancelled"
        #     memory = set_wizard(memory, wiz)
        #     return memory, wiz, "Understood. I cancelled the workplan wizard.", []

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
        token = _token_from_authorization(authorization)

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
            
            # if employer has 0 offices, handoff to Add Office agent
            if not office_dicts:
                wiz.draft["handoff_agent"] = "add_office"
                wiz.draft["handoff_reason"] = "zero_offices"
                memory = set_wizard(memory, wiz)
                return (
                    memory,
                    wiz,
                    "No offices exist for this employer yet. Routing you to the Add Office agent.",
                    [],
                )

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
            definition = workplan_wizard_definition()
            wiz = advance_until_blocked(wizard=wiz, definition=definition)

            # If step 1 triggered a handoff, stop wizard here
            if wiz.draft.get("handoff_agent") == "add_office":
                memory = set_wizard(memory, wiz)
                # We return a response, but routing to add_office will happen in workstyle dispatcher (next section)
                return memory, wiz, wiz.draft.get("response_text") or "Let’s add an office.", ["office_id"]

            # IMPORTANT: If office selection now requires user action (confirm or choose),
            # return the specialized step-1 prompt immediately (do not fall through to the generic prompt).
            if wiz.status in {"in_progress", "not_started"} and wiz.step == 1:
                needs_confirm = (
                    wiz.draft.get("office_needs_confirmation") is True
                    and bool(wiz.draft.get("office_candidate"))
                )
                no_match = bool(wiz.draft.get("office_no_match"))

                if needs_confirm or no_match:
                    step_def = definition.step_def(1)
                    print("Step def: ", step_def)
                    missing = step_missing(wiz.draft, step_def) if step_def else ["office_id"]
                    memory = set_wizard(memory, wiz)
                    prompt = """
                    
                    """
                    

                    return memory, wiz, wizard_prompt(wiz), missing

        except Exception as exc:
            wiz.draft["office_api_error"] = str(exc)


    # if wiz.status == "cancelled":
    #     memory = set_wizard(memory, wiz)
    #     return (
    #         memory,
    #         wiz,
    #         "Understood. I cancelled the workplan wizard. If you want to start again, say 'create a workplan'.",
    #         [],
    #     )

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
