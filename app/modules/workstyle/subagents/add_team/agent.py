from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel

from app.llm.service import LLMService
from app.memory.merge import deep_merge
from app.memory.wizard import WizardState
from app.memory.wizard_engine import (
    StepDef,
    WizardDefinition,
    advance_until_blocked,
    step_missing,
)

from app.modules.workstyle.subagents.add_team.contracts import (
    TeamMultiExtract,
    TeamStep1Extract,
    TeamStep2Extract,
    TeamStep3Extract,
    TeamStep4Extract,
    TeamStep5Extract,
    QuestionDetection,
    SkipDecision,
)
from app.modules.workstyle.subagents.add_team.prompts import (
    TEAM_MULTI_EXTRACT_PROMPT,
    TEAM_QUESTION_DETECT_PROMPT,
    TEAM_SKIP_INTENT_PROMPT,
    step_system_prompt,
)

from app.integrations.workplan.client import WorkplanApiClient


WIZARD_SCENARIO = "add_team.create"
TOTAL_STEPS = 5
_MEMORY_KEY = "add_team_wizard"


# ── Wizard definition ──────────────────────────────────────────────

def _team_wizard_definition() -> WizardDefinition:
    return WizardDefinition(
        scenario=WIZARD_SCENARIO,
        steps=[
            StepDef(step=1, name="Team name",         required_slots=["team_name"]),
            StepDef(step=2, name="Office",             required_slots=["office_answered"]),
            StepDef(step=3, name="Manager",            required_slots=["manager_answered"]),
            StepDef(step=4, name="Overtime allowed",   required_slots=["overtime_answered"]),
            StepDef(step=5, name="Locations",          required_slots=["locations_answered"]),
        ],
    )


# ── Wizard state helpers ───────────────────────────────────────────

def _get_wiz(memory: Dict[str, Any]) -> Optional[WizardState]:
    raw = (memory or {}).get(_MEMORY_KEY)
    if not raw:
        return None
    try:
        return WizardState.model_validate(raw)
    except Exception:
        return None


def _set_wiz(memory: Dict[str, Any], wiz: WizardState) -> Dict[str, Any]:
    out = dict(memory or {})
    out[_MEMORY_KEY] = wiz.model_dump()
    return out


def _ensure_wiz(memory: Dict[str, Any]) -> Tuple[Dict[str, Any], WizardState]:
    wiz = _get_wiz(memory)
    if wiz is None or wiz.scenario != WIZARD_SCENARIO or wiz.status == "completed":
        wiz = WizardState(scenario=WIZARD_SCENARIO, step=1, status="in_progress", draft={})
    elif wiz.status == "not_started":
        wiz.status = "in_progress"
    return _set_wiz(memory, wiz), wiz


# ── LLM helpers ────────────────────────────────────────────────────

def _llm_extract(llm: LLMService, *, system_prompt: str, user_text: str, model: type[BaseModel]) -> Optional[BaseModel]:
    _, obj = llm.infer_structured(
        system_prompt=system_prompt,
        user_prompt=f"User text: {user_text}",
        output_model=model,
    )
    return obj


_SKIP_WORDS = {
    "skip", "skip it", "skip this", "use default", "use defaults", "default",
    "keep default", "leave default", "not needed", "no need", "ignore", "leave it",
    "doesn't matter", "doesnt matter", "none", "empty", "no",
}


def _is_skip_intent(llm: LLMService, text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    if t in _SKIP_WORDS:
        return True
    obj = _llm_extract(llm, system_prompt=TEAM_SKIP_INTENT_PROMPT, user_text=text, model=SkipDecision)
    return bool(getattr(obj, "skip", False))


def _is_question(llm: LLMService, text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    obj = _llm_extract(llm, system_prompt=TEAM_QUESTION_DETECT_PROMPT, user_text=text, model=QuestionDetection)
    return bool(getattr(obj, "is_question", False))


# ── Multi-step extraction ──────────────────────────────────────────

def _multi_extract_patch(llm: LLMService, *, user_text: str) -> Dict[str, Any]:
    obj = _llm_extract(llm, system_prompt=TEAM_MULTI_EXTRACT_PROMPT, user_text=user_text, model=TeamMultiExtract)
    ex = obj if isinstance(obj, TeamMultiExtract) else TeamMultiExtract()

    patch: Dict[str, Any] = {}
    if ex.team_name:
        patch["team_name"] = ex.team_name.strip()
    if ex.office_name is not None:
        patch["office_name"] = ex.office_name.strip()
        patch["office_answered"] = True
    if ex.manager_name is not None:
        patch["manager_name"] = ex.manager_name.strip()
        patch["manager_answered"] = True
    if ex.is_overtime_allowed is not None:
        patch["is_overtime_allowed"] = ex.is_overtime_allowed
        patch["overtime_answered"] = True
    if ex.locations is not None:
        patch["locations"] = [loc.strip() for loc in ex.locations if loc.strip()]
        patch["locations_answered"] = True
    return patch


# ── Single-step extraction ─────────────────────────────────────────

def _extract_for_step(llm: LLMService, *, step: int, user_text: str) -> Dict[str, Any]:
    if step == 1:
        if _is_skip_intent(llm, user_text):
            return {}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(1), user_text=user_text, model=TeamStep1Extract)
        ex = obj if isinstance(obj, TeamStep1Extract) else TeamStep1Extract()
        return {"team_name": ex.team_name.strip()} if ex.team_name else {}

    if step == 2:
        if _is_skip_intent(llm, user_text):
            return {"office_name": "", "office_answered": True}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(2), user_text=user_text, model=TeamStep2Extract)
        ex = obj if isinstance(obj, TeamStep2Extract) else TeamStep2Extract()
        if ex.office_name:
            return {"office_name": ex.office_name.strip(), "office_answered": True}
        return {}

    if step == 3:
        if _is_skip_intent(llm, user_text):
            return {"manager_name": "", "manager_answered": True}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(3), user_text=user_text, model=TeamStep3Extract)
        ex = obj if isinstance(obj, TeamStep3Extract) else TeamStep3Extract()
        if ex.manager_name:
            return {"manager_name": ex.manager_name.strip(), "manager_answered": True}
        return {}

    if step == 4:
        if _is_skip_intent(llm, user_text):
            return {"is_overtime_allowed": False, "overtime_answered": True}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(4), user_text=user_text, model=TeamStep4Extract)
        ex = obj if isinstance(obj, TeamStep4Extract) else TeamStep4Extract()
        if ex.is_overtime_allowed is not None:
            return {"is_overtime_allowed": ex.is_overtime_allowed, "overtime_answered": True}
        return {}

    if step == 5:
        if _is_skip_intent(llm, user_text):
            return {"locations": [], "locations_answered": True}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(5), user_text=user_text, model=TeamStep5Extract)
        ex = obj if isinstance(obj, TeamStep5Extract) else TeamStep5Extract()
        if ex.locations is not None:
            return {"locations": [loc.strip() for loc in ex.locations if loc.strip()], "locations_answered": True}
        return {}

    return {}


# ── Prompts ────────────────────────────────────────────────────────

def _wizard_prompt(wiz: WizardState) -> str:
    d = wiz.draft
    step = wiz.step

    if wiz.status == "awaiting_confirmation":
        return (
            "Please review the team details below and reply **confirm** to create it.\n\n"
            + _summarize_draft(d)
        )

    if step == 1:
        return (
            f"Step 1/{TOTAL_STEPS} — Team name\n"
            "Provide the team name.\n"
            "Example: Engineering Team"
        )
    if step == 2:
        return (
            f"Step 2/{TOTAL_STEPS} — Office (optional)\n"
            "Provide the office name this team belongs to, or type **skip** to continue without one.\n"
            "Example: Cairo HQ"
        )
    if step == 3:
        return (
            f"Step 3/{TOTAL_STEPS} — Manager (optional)\n"
            "Provide the manager name, or type **skip** to continue without one.\n"
            "Example: Ahmed Hassan"
        )
    if step == 4:
        return (
            f"Step 4/{TOTAL_STEPS} — Overtime allowed (optional)\n"
            "Is overtime allowed for this team? Reply **yes** or **no**, or type **skip** to default to no.\n"
        )
    if step == 5:
        return (
            f"Step 5/{TOTAL_STEPS} — Locations (optional)\n"
            "Provide location names (comma-separated), or type **skip** to continue without any.\n"
            "Example: Cairo, Alexandria"
        )
    return f"Step {step}/{TOTAL_STEPS}"


def _summarize_draft(d: Dict[str, Any]) -> str:
    locations = d.get("locations") or []
    loc_display = ", ".join(locations) if locations else "(none)"
    lines = [
        f"- **Team name**: {d.get('team_name', '—')}",
        f"- **Office**: {d.get('office_name') or '(none)'}",
        f"- **Manager**: {d.get('manager_name') or '(none)'}",
        f"- **Overtime allowed**: {'Yes' if d.get('is_overtime_allowed') else 'No'}",
        f"- **Locations**: {loc_display}",
    ]
    return "\n".join(lines)


# ── Apply user text to wizard ──────────────────────────────────────

def _apply_user_text(llm: LLMService, *, wiz: WizardState, user_text: str) -> WizardState:
    definition = _team_wizard_definition()

    if wiz.status not in {"in_progress", "not_started"}:
        return wiz

    # 1) Multi-step extraction (explicit labels)
    multi_patch = _multi_extract_patch(llm, user_text=user_text)
    if multi_patch:
        wiz.draft = deep_merge(wiz.draft, multi_patch)

    # 2) Single-step extraction for current step if still missing
    st = definition.step_def(wiz.step)
    if st:
        missing_now = step_missing(wiz.draft, st)
        if missing_now:
            patch = _extract_for_step(llm, step=wiz.step, user_text=user_text)
            if patch:
                wiz.draft = deep_merge(wiz.draft, patch)

    # 3) Advance
    wiz = advance_until_blocked(wizard=wiz, definition=definition)
    return wiz


# ── API call ───────────────────────────────────────────────────────

def _build_create_team_payload(
    draft: Dict[str, Any],
    *,
    employer_id: str,
) -> Dict[str, Any]:
    locations = draft.get("locations") or []
    location_objects = [{"id": "", "name": name} for name in locations]

    office_name = draft.get("office_name") or ""
    manager_name = draft.get("manager_name") or ""

    return {
        "employerId": employer_id,
        "isOverTimeAllowed": bool(draft.get("is_overtime_allowed", False)),
        "locations": location_objects,
        "manager": {"id": "", "name": manager_name},
        "office": {"id": "", "name": office_name},
        "status": "ACTIVE",
        "teamName": draft.get("team_name", ""),
        "whoCanView": [],
        "workPlan": {"id": "", "name": ""},
    }


def _create_team_via_api(
    *,
    draft: Dict[str, Any],
    employer_id: str,
    bearer_token: Optional[str],
    workplan_api_base_url: str,
) -> Dict[str, Any]:
    payload = _build_create_team_payload(draft, employer_id=employer_id)
    client = WorkplanApiClient(
        base_url=workplan_api_base_url,
        client_id="GEMPR_ADMIN_WEB_PORTAL",
        timeout_seconds=10,
        max_retries=3,
    )
    return client.create_team(payload=payload, bearer_token=bearer_token)


# ── Main entry point ───────────────────────────────────────────────

def handle_add_team_agent(
    *,
    llm: LLMService,
    memory: Dict[str, Any],
    user_text: str,
    employer_id: str = "",
    authorization: Optional[str] = None,
    workplan_api_base_url: Optional[str] = None,
) -> Tuple[Dict[str, Any], str, List[str], bool, Optional[Dict[str, Any]]]:
    """
    Add Team wizard.

    Returns: (memory, prompt, missing_fields, done, created_team)
    """
    memory, wiz = _ensure_wiz(memory)

    # ── Question detection: reroute signal ──────────────────────────
    if user_text.strip() and wiz.step >= 1 and _is_question(llm, user_text):
        prompt = (
            "It looks like you're asking a question. "
            "I'll route this to the knowledge assistant.\n\n"
            "When you're ready to continue adding the team, just provide the requested information."
        )
        memory = _set_wiz(memory, wiz)
        definition = _team_wizard_definition()
        st = definition.step_def(wiz.step)
        missing = step_missing(wiz.draft, st) if st else []
        return memory, prompt, missing, False, None

    # ── Confirmation step ───────────────────────────────────────────
    if wiz.status == "awaiting_confirmation":
        t = (user_text or "").strip().lower()
        if t in {"confirm", "yes", "y", "ok", "sure", "go ahead", "create", "create it"}:
            if workplan_api_base_url:
                try:
                    token = (authorization or "").removeprefix("Bearer ").strip() or None
                    result = _create_team_via_api(
                        draft=wiz.draft,
                        employer_id=employer_id,
                        bearer_token=token,
                        workplan_api_base_url=workplan_api_base_url,
                    )
                    created = {
                        "id": result.get("id") or result.get("content", {}).get("data", {}).get("id", ""),
                        "name": wiz.draft.get("team_name", ""),
                        "raw_response": result,
                    }
                    wiz.status = "completed"
                    memory = _set_wiz(memory, wiz)
                    return (
                        memory,
                        f"Team **{wiz.draft.get('team_name')}** created successfully.",
                        [],
                        True,
                        created,
                    )
                except Exception as exc:
                    wiz.status = "in_progress"
                    memory = _set_wiz(memory, wiz)
                    return memory, f"Failed to create team: {exc}", [], False, None
            else:
                created = {"id": "", "name": wiz.draft.get("team_name", "")}
                wiz.status = "completed"
                memory = _set_wiz(memory, wiz)
                return (
                    memory,
                    f"Team **{wiz.draft.get('team_name')}** added (no API configured).",
                    [],
                    True,
                    created,
                )

        # Not confirmed — re-show summary
        prompt = _wizard_prompt(wiz)
        memory = _set_wiz(memory, wiz)
        return memory, prompt, [], False, None

    # ── Normal flow: apply user text ────────────────────────────────
    wiz = _apply_user_text(llm, wiz=wiz, user_text=user_text)
    memory = _set_wiz(memory, wiz)

    definition = _team_wizard_definition()
    st = definition.step_def(wiz.step)
    missing = step_missing(wiz.draft, st) if st and wiz.status in {"in_progress", "not_started"} else []

    prompt = _wizard_prompt(wiz)
    done = wiz.status == "completed"

    return memory, prompt, missing, done, None
