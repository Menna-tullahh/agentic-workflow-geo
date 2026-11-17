from __future__ import annotations

from difflib import SequenceMatcher
from datetime import datetime
from typing import Any, Dict, List, Tuple

from app.integrations.shift.client import ShiftApiClient
from app.integrations.shift.payload_builder import build_create_shift_payload
from app.integrations.workplan.client import WorkplanApiClient

from app.llm.service import LLMService
from app.memory.manager import is_affirmative, is_negative
from app.memory.merge import deep_merge
from app.memory.wizard import WizardState, ensure_wizard, get_wizard, set_wizard
from app.memory.wizard_engine import StepDef, WizardDefinition, advance_until_blocked, step_missing

from app.modules.workstyle.subagents.workplan.step1.utils import _ensure_office_selected

from app.modules.workstyle.subagents.shift.contracts import (
    Step1Extract,
    Step2Extract,
    Step3Extract,
    Step4Extract,
    Step5Extract,
    Step6Extract,
    Step7Extract,
    Step8Extract,
    Step9Extract,
    Step10Extract,
)
from app.modules.workstyle.subagents.shift.edit_process import _clear_step_fields, _llm_parse_edit_request
from app.modules.workstyle.subagents.shift.llm_extract import _llm_extract, is_skip_intent
from app.modules.workstyle.subagents.shift.selectors import _ensure_named_item_selected
from app.modules.workstyle.subagents.shift.steps_prompt import _step_system_prompt
from app.modules.workstyle.subagents.shift.utils import WIZARD_SCENARIO, _token_from_authorization, summarize_draft
from app.modules.workstyle.subagents.shift.wizard_request_prompt import wizard_prompt
from app.modules.workstyle.subagents.shift.validators import (
    validate_no_overlapping_employee_shifts,
    validate_not_before_now,
)



def _create_shift_from_wizard(
    *,
    draft: dict,
    bearer_token: str | None,
    employee_api_base_url: str,
    shift_api_base_url: str,
    draft_mode: bool,
) -> dict:
    payload = build_create_shift_payload(draft, draft_mode=draft_mode)
    client = ShiftApiClient(
        employee_base_url=employee_api_base_url,
        shift_base_url=shift_api_base_url,
        client_id="GEMPR_ADMIN_WEB_PORTAL",
        timeout_seconds=10,
        max_retries=3,
    )
    return client.create_shift(payload=payload, bearer_token=bearer_token)


def shift_wizard_definition() -> WizardDefinition:
    def validate_dates(draft: Dict[str, Any]) -> List[str]:
        rc = draft.get("recurring_choice")
        if rc == "one_time":
            if not draft.get("start_date") or not draft.get("end_date"):
                return ["start_date", "end_date"]
            return []
        missing: List[str] = []
        if not draft.get("start_date"):
            missing.append("start_date")
        if not draft.get("end_date"):
            missing.append("end_date")
        return missing

    def validate_break_type(draft: Dict[str, Any]) -> List[str]:
        b = draft.get("break") or {}
        if not isinstance(b, dict) or not b.get("answered"):
            return ["break.answered"]
        if b.get("skipped") is True:
            return []
        if b.get("break_type") not in ("paid", "unpaid"):
            return ["break.break_type"]
        return []

    def validate_break_duration(draft: Dict[str, Any]) -> List[str]:
        b = draft.get("break") or {}
        if not isinstance(b, dict):
            return []
        if b.get("skipped") is True:
            return []
        if b.get("break_type") in ("paid", "unpaid") and b.get("duration_minutes") is None:
            return ["break.duration_minutes"]
        duration_minutes = b.get("duration_minutes")
        if duration_minutes is not None:
            start_time = draft.get("start_time")
            end_time = draft.get("end_time")
            if start_time and end_time:
                try:
                    fmt = "%H:%M"
                    t_start = datetime.strptime(start_time, fmt)
                    t_end = datetime.strptime(end_time, fmt)
                    shift_minutes = (t_end - t_start).seconds // 60
                    if shift_minutes <= 0:
                        shift_minutes += 24 * 60  # overnight shift
                    if int(duration_minutes) >= shift_minutes:
                        return ["break.duration_minutes"]
                except ValueError:
                    pass
        return []

    steps = [
        StepDef(step=1, name="Shift name", required_slots=["shift_name"]),
        StepDef(step=2, name="Recurrence", required_slots=["recurring_choice"]),
        StepDef(step=3, name="Dates", required_slots=["start_date", "end_date"], validator=validate_dates),
        StepDef(step=4, name="Times", required_slots=["start_time", "end_time"]),
        StepDef(step=5, name="Office", required_slots=["office_id", "office_name"]),
        StepDef(step=6, name="Team", required_slots=["team_id", "team_name"]),
        StepDef(step=7, name="Employees", required_slots=["employees"]),
        StepDef(step=8, name="Break type", required_slots=["break.answered"], validator=validate_break_type),
        StepDef(step=9, name="Break duration", required_slots=[], validator=validate_break_duration),
        StepDef(step=10, name="Confirm", required_slots=[]),
    ]
    return WizardDefinition(scenario=WIZARD_SCENARIO, steps=steps)


def ensure_shift_wizard(memory: Dict[str, Any]) -> Tuple[Dict[str, Any], WizardState]:
    memory = ensure_wizard(memory, scenario=WIZARD_SCENARIO)
    wiz = get_wizard(memory)
    assert wiz is not None
    if wiz.status == "not_started":
        wiz.status = "in_progress"
    return memory, wiz


def next_prompt_and_missing(wizard: WizardState) -> Tuple[str, List[str]]:
    definition = shift_wizard_definition()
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


def _extract_for_step(
    llm: LLMService,
    *,
    step: int,
    user_text: str,
    draft: Dict[str, Any],
) -> Tuple[Any, Dict[str, Any]]:
    if step == 1:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(1), user_text=user_text, model=Step1Extract)
        patch: Dict[str, Any] = {}
        if ex and ex.shift_name:
            patch["shift_name"] = ex.shift_name.strip()
        return ex, patch

    if step == 2:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(2), user_text=user_text, model=Step2Extract)
        patch: Dict[str, Any] = {}
        if ex and ex.recurring_choice:
            patch["recurring_choice"] = ex.recurring_choice
            if ex.recurring_choice == "one_time":
                patch["recurring"] = False
                patch["recurring_style"] = None
            elif ex.recurring_choice == "weekly":
                patch["recurring"] = True
                patch["recurring_style"] = "WEEKLY"
            elif ex.recurring_choice == "monthly":
                patch["recurring"] = True
                patch["recurring_style"] = "MONTHLY"
        return ex, patch

    if step == 3:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(3), user_text=user_text, model=Step3Extract)
        patch: Dict[str, Any] = {}
        if not ex:
            return ex, patch

        import re as _re
        current_year = datetime.now().year
        user_year_match = _re.search(r'\b(20\d{2})\b', user_text)
        user_explicit_year = int(user_year_match.group(1)) if user_year_match else None

        def _fix_year(date_str: str) -> str:
            if not date_str or len(date_str) < 4:
                return date_str
            extracted_year = int(date_str[:4])
            target_year = user_explicit_year if user_explicit_year else current_year
            if extracted_year != target_year:
                return str(target_year) + date_str[4:]
            return date_str

        if draft.get("recurring_choice") == "one_time":
            if ex.date:
                patch["start_date"] = _fix_year(ex.date)
                patch["end_date"] = _fix_year(ex.date)
        else:
            if ex.start_date:
                patch["start_date"] = _fix_year(ex.start_date)
            if ex.end_date:
                patch["end_date"] = _fix_year(ex.end_date)
        return ex, patch

    if step == 4:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(4), user_text=user_text, model=Step4Extract)
        patch: Dict[str, Any] = {}
        if ex and ex.start_time:
            patch["start_time"] = ex.start_time
        if ex and ex.end_time:
            patch["end_time"] = ex.end_time
        return ex, patch

    if step == 5:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(5), user_text=user_text, model=Step5Extract)
        patch: Dict[str, Any] = {}
        if ex and ex.office_id:
            patch["office_id"] = ex.office_id
        if ex and ex.office_name:
            patch["office_name"] = ex.office_name
        return ex, patch

    if step == 6:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(6), user_text=user_text, model=Step6Extract)
        patch: Dict[str, Any] = {}
        if ex and ex.team_id:
            patch["team_id"] = ex.team_id
        if ex and ex.team_name:
            patch["team_name"] = ex.team_name
        return ex, patch

    if step == 7:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(7), user_text=user_text, model=Step7Extract)
        patch: Dict[str, Any] = {}
        if not ex:
            return ex, patch
        if ex.all_employees:
            patch["employees_all"] = True
        if ex.employee_names:
            patch["employee_names"] = [x.strip() for x in ex.employee_names if x.strip()]
        if ex.employee_ids:
            patch["employee_ids"] = [x.strip() for x in ex.employee_ids if x.strip()]
        return ex, patch

    if step == 8:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(8), user_text=user_text, model=Step8Extract)
        patch: Dict[str, Any] = {"break": {"answered": True}}
        if (ex and ex.skip) or is_skip_intent(llm, user_text):
            patch["break"]["skipped"] = True
            return ex, patch
        if ex and ex.break_type:
            patch["break"]["skipped"] = False
            patch["break"]["break_type"] = ex.break_type
        return ex, patch

    if step == 9:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(9), user_text=user_text, model=Step9Extract)
        patch: Dict[str, Any] = {}
        if (ex and ex.skip) or is_skip_intent(llm, user_text):
            # user can skip duration only if break is skipped; validator will enforce correctly.
            return ex, patch
        if ex and ex.duration_minutes is not None:
            patch = {"break": {"duration_minutes": int(ex.duration_minutes)}}
        return ex, patch

    if step == 10:
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(10), user_text=user_text, model=Step10Extract)
        return ex, {}

    return None, {}


def apply_user_text(llm: LLMService, *, wizard: WizardState, user_text: str) -> WizardState:
    definition = shift_wizard_definition()
    if wizard.status not in {"in_progress", "not_started"}:
        return wizard

    st = definition.step_def(wizard.step)
    if st:
        missing_now = step_missing(wizard.draft, st)
        if st.validator:
            for x in (st.validator(wizard.draft) or []):
                if x not in missing_now:
                    missing_now.append(x)

        if missing_now:
            ex, patch = _extract_for_step(llm, step=wizard.step, user_text=user_text, draft=wizard.draft)
            # if ex and getattr(ex, "cancel", False) is True:
            #     wizard.status = "cancelled"
            #     return wizard
            # if ex and getattr(ex, "restart", False) is True:
            #     wizard.step = 1
            #     wizard.status = "in_progress"
            #     wizard.draft = {}
            #     return wizard
            if patch:
                wizard.draft = deep_merge(wizard.draft, patch)

    wizard = advance_until_blocked(wizard=wizard, definition=definition)
    return wizard


def _best_employee_match(name: str, employees: List[Dict[str, str]], *, min_score: float = 0.72) -> Dict[str, str] | None:
    q = " ".join(name.strip().casefold().split())
    if not q:
        return None
    best = None
    best_score = 0.0
    for e in employees:
        n = " ".join(str(e.get("name") or "").strip().casefold().split())
        if not n:
            continue
        score = SequenceMatcher(None, q, n).ratio()
        if score > best_score:
            best_score = score
            best = e
    if best and best_score >= min_score:
        return best
    return None


def handle_shift_wizard(
    llm: LLMService,
    *,
    memory: Dict[str, Any],
    user_text: str,
    authorization: str | None,
    employee_api_base_url: str | None,
    shift_api_base_url: str | None,
    workplan_api_base_url: str | None,
) -> Tuple[Dict[str, Any], WizardState, str, List[str]]:
    memory, wiz = ensure_shift_wizard(memory)
    prev_step = wiz.step

    # -------- edit-any-step (workplan-style) --------
    llm_extract_adapter = lambda model_cls, sys, usr: _llm_extract(llm, system_prompt=sys, user_text=usr, model=model_cls)

    edit = _llm_parse_edit_request(llm_extract=llm_extract_adapter, user_text=user_text, current_step=wiz.step)
    if edit:
        target_step, remainder = edit
        wiz.status = "in_progress"
        wiz.step = target_step
        _clear_step_fields(wiz.draft, target_step)
        memory = set_wizard(memory, wiz)
        if not remainder:
            prompt, missing = next_prompt_and_missing(wiz)
            return memory, wiz, prompt, missing
        user_text = remainder

    # -------- confirmation handling --------
    if wiz.status == "awaiting_confirmation":
        ex = _llm_extract(llm, system_prompt=_step_system_prompt(10), user_text=user_text, model=Step10Extract)

        # if (ex and ex.cancel) or is_negative(user_text):
        #     wiz.status = "cancelled"
        #     memory = set_wizard(memory, wiz)
        #     return memory, wiz, "Understood. I cancelled the shift wizard.", []

        # if ex and ex.restart:
        #     wiz.step = 1
        #     wiz.status = "in_progress"
        #     wiz.draft = {}
        #     memory = set_wizard(memory, wiz)
        #     prompt, missing = next_prompt_and_missing(wiz)
        #     return memory, wiz, prompt, missing

        confirmed = False
        if ex and ex.confirm:
            confirmed = True
        elif is_affirmative(user_text):
            confirmed = True

        if not confirmed:
            prompt, missing = next_prompt_and_missing(wiz)
            memory = set_wizard(memory, wiz)
            return memory, wiz, prompt, missing

        draft_mode = True
        if ex and ex.publish and not ex.save_draft:
            draft_mode = False
        if ex and ex.save_draft and not ex.publish:
            draft_mode = True

        token = _token_from_authorization(authorization)
        if not employee_api_base_url or not shift_api_base_url:
            memory = set_wizard(memory, wiz)
            return memory, wiz, "Shift/Employee API base URL is not configured.", []

        # ---------------- validations ----------------
        validation_errors: List[str] = []

        # (2) time/date not before now
        # validation_errors.extend(validate_not_before_now(wiz.draft))

        # (1) overlap check per employee
        token = _token_from_authorization(authorization)
        if employee_api_base_url and shift_api_base_url:
            # fetch shifts per employee
            client = ShiftApiClient(
                employee_base_url=employee_api_base_url,
                shift_base_url=shift_api_base_url,
                client_id="GEMPR_ADMIN_WEB_PORTAL",
                timeout_seconds=10,
                max_retries=3,
            )

            emp_shifts_by_id: Dict[str, List[Dict[str, Any]]] = {}
            for emp in (wiz.draft.get("employees") or []):
                if not isinstance(emp, dict):
                    continue
                eid = str(emp.get("id") or "").strip()
                if not eid:
                    continue
                try:
                    raw_shifts = client.list_employee_shifts(bearer_token=token, employee_id=eid)
                    emp_shifts_by_id[eid] = [x.raw for x in raw_shifts]
                except Exception:
                    # Defensive: if one employee fetch fails, do not hard-block creation.
                    # You can choose to block later if you want strict behavior.
                    continue

            validation_errors.extend(
                validate_no_overlapping_employee_shifts(
                    draft=wiz.draft,
                    employee_shifts_by_employee_id=emp_shifts_by_id,
                )
            )

        if validation_errors:
            # Stay in confirmation state; tell user to edit relevant step(s)
            msg = "Cannot create shift due to validation: \n" + "\n".join(f"- {e}" for e in validation_errors)
            msg += "\n\nYou can edit steps, e.g. 'edit step 3' (dates) or 'edit step 4' (time) or change employees."
            memory = set_wizard(memory, wiz)
            return memory, wiz, msg, []

        try:
            created = _create_shift_from_wizard(
                draft=wiz.draft,
                bearer_token=token,
                employee_api_base_url=employee_api_base_url,
                shift_api_base_url=shift_api_base_url,
                draft_mode=draft_mode,
            )
            wiz.status = "completed"
            wiz.draft["created_shift"] = created
            wiz.draft["published"] = not draft_mode
            memory = set_wizard(memory, wiz)
            return memory, wiz, ("Shift published successfully." if not draft_mode else "Shift saved as draft successfully."), []
        except Exception as exc:
            memory = set_wizard(memory, wiz)
            return memory, wiz, f"Failed to create shift: {exc}", []

    # -------- normal flow extraction --------
    wiz = apply_user_text(llm, wizard=wiz, user_text=user_text)
    advanced_this_turn = (wiz.step != prev_step)

    # -------- step 5 office selection (reuse workplan) --------
    should_handle_office = (
        wiz.status in {"in_progress", "not_started"}
        and (
            wiz.draft.get("office_needs_confirmation")
            or wiz.draft.get("office_no_match")
            or (wiz.step == 5 and not advanced_this_turn)  # only if user was already on step 5
        )
    )

    if should_handle_office:
        if not workplan_api_base_url:
            memory = set_wizard(memory, wiz)
            return memory, wiz, "Workplan API base URL is not configured; cannot retrieve offices.", ["office_id"]

        token = _token_from_authorization(authorization)
        client = WorkplanApiClient(
            base_url=workplan_api_base_url,
            client_id="GEMPR_ADMIN_WEB_PORTAL",
            timeout_seconds=10,
            max_retries=3,
        )
        offices = client.list_offices(bearer_token=token)
        office_dicts = [{"id": o.id, "name": o.name} for o in offices]

        wiz.draft = _ensure_office_selected(
            draft=wiz.draft,
            user_text=user_text,
            offices=office_dicts,
            llm_extract=llm_extract_adapter,
        )
        if wiz.draft.get("office_id") and not wiz.draft.get("office_name"):
            office_id = str(wiz.draft["office_id"])
            match = next((o for o in office_dicts if str(o.get("id")) == office_id), None)
            if match:
                wiz.draft["office_name"] = match.get("name")

        # If office is selected, remove office_no_match (must not persist)
        if wiz.draft.get("office_id"):
            wiz.draft.pop("office_no_match", None)
            wiz.draft.pop("office_needs_confirmation", None)
            wiz.draft.pop("office_candidate", None)

        # >>> THIS IS THE IMPORTANT PART (otherwise you will get stuck) <<<
        wiz = advance_until_blocked(wizard=wiz, definition=shift_wizard_definition())
        memory = set_wizard(memory, wiz)

        prompt, missing = next_prompt_and_missing(wiz)
        return memory, wiz, prompt, missing

    # -------- step 6 team selection --------
    should_handle_team = (
        wiz.status in {"in_progress", "not_started"}
        and (
            wiz.draft.get("team_needs_confirmation")
            or wiz.draft.get("team_no_match")
            or (wiz.step == 6 and not advanced_this_turn)
        )
    )   
    if should_handle_team:
        if not employee_api_base_url or not shift_api_base_url:
            memory = set_wizard(memory, wiz)
            return memory, wiz, "Employee API base URL is not configured; cannot retrieve teams.", ["team_id"]

        token = _token_from_authorization(authorization)
        client = ShiftApiClient(
            employee_base_url=employee_api_base_url,
            shift_base_url=shift_api_base_url,
            client_id="GEMPR_ADMIN_WEB_PORTAL",
            timeout_seconds=10,
            max_retries=3,
        )
        teams = client.list_teams(bearer_token=token)
        team_dicts = [{"id": t.id, "name": t.name} for t in teams]

        wiz.draft = _ensure_named_item_selected(
            draft=wiz.draft,
            user_text=user_text,
            items=team_dicts,
            name_key="team_name",
            id_key="team_id",
            options_key="team_options",
            needs_confirmation_key="team_needs_confirmation",
            candidate_key="team_candidate",
            no_match_key="team_no_match",
            llm_extract=llm_extract_adapter,
        )

        if wiz.draft.get("team_id") and not wiz.draft.get("team_name"):
            tid = str(wiz.draft["team_id"])
            match = next((t for t in team_dicts if str(t.get("id")) == tid), None)
            if match:
                wiz.draft["team_name"] = match.get("name")
                

        if wiz.draft.get("team_id"):
            wiz.draft.pop("team_no_match", None)
            wiz.draft.pop("team_needs_confirmation", None)
            wiz.draft.pop("team_candidate", None)

        # IMPORTANT: advance wizard now that team is set
        wiz = advance_until_blocked(wizard=wiz, definition=shift_wizard_definition())
        memory = set_wizard(memory, wiz)

        prompt, missing = next_prompt_and_missing(wiz)
        return memory, wiz, prompt, missing
    # -------- step 7 employees selection --------
    if wiz.status in {"in_progress", "not_started"} and wiz.step == 7 and not advanced_this_turn:
        team_id = wiz.draft.get("team_id")
        if not team_id:
            wiz.step = 6
            memory = set_wizard(memory, wiz)
            prompt, missing = next_prompt_and_missing(wiz)
            return memory, wiz, prompt, missing

        if not employee_api_base_url or not shift_api_base_url:
            memory = set_wizard(memory, wiz)
            return memory, wiz, "Employee API base URL is not configured; cannot retrieve employees.", ["employees"]

        token = _token_from_authorization(authorization)
        client = ShiftApiClient(
            employee_base_url=employee_api_base_url,
            shift_base_url=shift_api_base_url,
            client_id="GEMPR_ADMIN_WEB_PORTAL",
            timeout_seconds=10,
            max_retries=3,
        )
        employees = client.list_employees(bearer_token=token, team_id=str(team_id))
        emp_dicts = [{"id": e.id, "name": e.name} for e in employees]
        wiz.draft["employee_options"] = emp_dicts

        # apply extraction if not already filled
        ex, patch = _extract_for_step(llm, step=7, user_text=user_text, draft=wiz.draft)
        if patch:
            wiz.draft = deep_merge(wiz.draft, patch)

        all_flag = bool(wiz.draft.get("employees_all"))
        ids = wiz.draft.get("employee_ids") or []
        names = wiz.draft.get("employee_names") or []

        selected: List[Dict[str, str]] = []
        if all_flag:
            selected = emp_dicts
        elif ids:
            idset = {str(x) for x in ids}
            selected = [e for e in emp_dicts if str(e.get("id")) in idset]
        elif names:
            unmatched: List[str] = []
            for n in names:
                m = _best_employee_match(n, emp_dicts)
                if m:
                    selected.append({"id": m["id"], "name": m["name"]})
                else:
                    unmatched.append(n)
            if unmatched:
                wiz.draft["employees_no_match"] = True
                memory = set_wizard(memory, wiz)
                prompt, missing = next_prompt_and_missing(wiz)
                return memory, wiz, prompt, missing

        if selected:
            # ---------- VALIDATE HERE (must not pass step 7 until valid) ----------
            wiz.draft["employees_pending"] = selected  # pending until validation passes

            # Also validate "not before now" here (you asked validate date/time not before now)
            validation_errors: List[str] = []
            # validation_errors.extend(validate_not_before_now(wiz.draft))

            # Fetch existing shifts for each employee and validate overlaps
            emp_shifts_by_id: Dict[str, List[Dict[str, Any]]] = {}
            try:
                for e in selected:
                    eid = str(e.get("id") or "").strip()
                    if not eid:
                        continue
                    raw_shifts = client.list_employee_shifts(bearer_token=token, employee_id=eid)
                    emp_shifts_by_id[eid] = [x.raw for x in raw_shifts]
            except Exception as exc:
                # If we cannot validate, we should block this step (strict) since you said "must not pass"
                validation_errors.append(f"Failed to validate employee shifts overlap: {exc}")

            validation_errors.extend(
                validate_no_overlapping_employee_shifts(
                    draft=wiz.draft,
                    employee_shifts_by_employee_id=emp_shifts_by_id,
                )
            )

            if validation_errors:
                # Do NOT set employees; stay at step 7
                wiz.draft.pop("employees", None)
                wiz.draft["employees_overlap_errors"] = validation_errors
                memory = set_wizard(memory, wiz)

                msg = "Step 7/10 — Select employees\nOverlapping / invalid selection:\n"
                msg += "\n".join(f"- {e}" for e in validation_errors)
                msg += "\n\nFix by either:\n- choosing different employees\n- or editing dates/time (e.g. 'edit step 3' or 'edit step 4')\n"
                return memory, wiz, msg, ["employees"]

            # Passed validation => commit employees and clear pending/errors
            wiz.draft["employees"] = selected
            wiz.draft.pop("employees_pending", None)
            wiz.draft.pop("employees_overlap_errors", None)

            wiz.draft.pop("employees_no_match", None)
            wiz.draft.pop("employees_all", None)
            wiz.draft.pop("employee_names", None)
            wiz.draft.pop("employee_ids", None)

        memory = set_wizard(memory, wiz)
        wiz = advance_until_blocked(wizard=wiz, definition=shift_wizard_definition())

    # if reached end, ask confirmation
    if wiz.status in {"in_progress", "not_started"} and wiz.step >= 10:
        wiz.step = 10
        wiz.status = "awaiting_confirmation"
        memory = set_wizard(memory, wiz)

    prompt, missing = next_prompt_and_missing(wiz)
    memory = set_wizard(memory, wiz)
    return memory, wiz, prompt, missing
