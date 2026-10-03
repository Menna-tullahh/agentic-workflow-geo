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

from app.modules.workstyle.subagents.add_office.contracts import (
    OfficeMultiExtract,
    OfficeStep1Extract,
    OfficeStep2Extract,
    OfficeStep3Extract,
    OfficeStep4Extract,
    OfficeStep5Extract,
    OfficeStep6Extract,
    OfficeStep7Extract,
    OfficeStep8Extract,
    QuestionDetection,
    SkipDecision,
)
from app.modules.workstyle.subagents.add_office.prompts import (
    OFFICE_MULTI_EXTRACT_PROMPT,
    OFFICE_QUESTION_DETECT_PROMPT,
    OFFICE_SKIP_INTENT_PROMPT,
    step_system_prompt,
)

from app.integrations.workplan.client import WorkplanApiClient


WIZARD_SCENARIO = "add_office.create"
TOTAL_STEPS = 8
_MEMORY_KEY = "add_office_wizard"


# ── Wizard definition ──────────────────────────────────────────────

def _office_wizard_definition() -> WizardDefinition:
    return WizardDefinition(
        scenario=WIZARD_SCENARIO,
        steps=[
            StepDef(step=1, name="Office name",  required_slots=["name"]),
            StepDef(step=2, name="Country",       required_slots=["country"]),
            StepDef(step=3, name="City",          required_slots=["city"]),
            StepDef(step=4, name="Area",          required_slots=["area_answered"]),
            StepDef(step=5, name="Address",       required_slots=["address_answered"]),
            StepDef(step=6, name="Manager",       required_slots=["manager_answered"]),
            StepDef(step=7, name="Timezone",      required_slots=["timezone"]),
            StepDef(step=8, name="Daylight Saving Time", required_slots=["is_dst_answered"]),
        ],
    )


# ── Wizard state helpers (stored under a separate memory key) ──────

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
    obj = _llm_extract(llm, system_prompt=OFFICE_SKIP_INTENT_PROMPT, user_text=text, model=SkipDecision)
    return bool(getattr(obj, "skip", False))


def _is_question(llm: LLMService, text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    obj = _llm_extract(llm, system_prompt=OFFICE_QUESTION_DETECT_PROMPT, user_text=text, model=QuestionDetection)
    return bool(getattr(obj, "is_question", False))


# ── Multi-step extraction ──────────────────────────────────────────

def _multi_extract_patch(llm: LLMService, *, user_text: str) -> Dict[str, Any]:
    obj = _llm_extract(llm, system_prompt=OFFICE_MULTI_EXTRACT_PROMPT, user_text=user_text, model=OfficeMultiExtract)
    ex = obj if isinstance(obj, OfficeMultiExtract) else OfficeMultiExtract()

    patch: Dict[str, Any] = {}
    if ex.name:
        patch["name"] = ex.name.strip()
    if ex.country:
        patch["country"] = ex.country.strip()
    if ex.city:
        patch["city"] = ex.city.strip()
    if ex.area:
        patch["area"] = ex.area.strip()
        patch["area_answered"] = True
    if ex.address:
        patch["address"] = ex.address.strip()
        patch["address_answered"] = True
    if ex.manager:
        patch["manager"] = ex.manager.strip()
        patch["manager_answered"] = True
    if ex.timezone:
        patch["timezone"] = ex.timezone.strip()
    return patch


# ── Single-step extraction ─────────────────────────────────────────

def _extract_for_step(llm: LLMService, *, step: int, user_text: str) -> Dict[str, Any]:
    if step == 1:
        if _is_skip_intent(llm, user_text):
            return {}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(1), user_text=user_text, model=OfficeStep1Extract)
        ex = obj if isinstance(obj, OfficeStep1Extract) else OfficeStep1Extract()
        return {"name": ex.name.strip()} if ex.name else {}

    if step == 2:
        if _is_skip_intent(llm, user_text):
            return {}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(2), user_text=user_text, model=OfficeStep2Extract)
        ex = obj if isinstance(obj, OfficeStep2Extract) else OfficeStep2Extract()
        return {"country": ex.country.strip()} if ex.country else {}

    if step == 3:
        if _is_skip_intent(llm, user_text):
            return {}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(3), user_text=user_text, model=OfficeStep3Extract)
        ex = obj if isinstance(obj, OfficeStep3Extract) else OfficeStep3Extract()
        return {"city": ex.city.strip()} if ex.city else {}

    if step == 4:
        if _is_skip_intent(llm, user_text):
            return {"area": "", "area_answered": True}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(4), user_text=user_text, model=OfficeStep4Extract)
        ex = obj if isinstance(obj, OfficeStep4Extract) else OfficeStep4Extract()
        if ex.area:
            return {"area": ex.area.strip(), "area_answered": True}
        return {}

    if step == 5:
        if _is_skip_intent(llm, user_text):
            return {"address": "", "address_answered": True}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(5), user_text=user_text, model=OfficeStep5Extract)
        ex = obj if isinstance(obj, OfficeStep5Extract) else OfficeStep5Extract()
        if ex.address:
            return {"address": ex.address.strip(), "address_answered": True}
        return {}

    if step == 6:
        if _is_skip_intent(llm, user_text):
            return {"manager": "", "manager_answered": True}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(6), user_text=user_text, model=OfficeStep6Extract)
        ex = obj if isinstance(obj, OfficeStep6Extract) else OfficeStep6Extract()
        if ex.manager:
            return {"manager": ex.manager.strip(), "manager_answered": True}
        return {}

    if step == 7:
        if _is_skip_intent(llm, user_text):
            return {}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(7), user_text=user_text, model=OfficeStep7Extract)
        ex = obj if isinstance(obj, OfficeStep7Extract) else OfficeStep7Extract()
        return {"timezone": ex.timezone.strip()} if ex.timezone else {}

    if step == 8:
        if _is_skip_intent(llm, user_text):
            return {"is_dst_applied": False, "is_dst_answered": True}
        obj = _llm_extract(llm, system_prompt=step_system_prompt(8), user_text=user_text, model=OfficeStep8Extract)
        ex = obj if isinstance(obj, OfficeStep8Extract) else OfficeStep8Extract()
        if ex.is_dst_applied is not None:
            return {"is_dst_applied": ex.is_dst_applied, "is_dst_answered": True}
        return {}

    return {}


# ── Prompts ────────────────────────────────────────────────────────

def _progress_summary(d: Dict[str, Any], current_step: int) -> str:
    """Show filled fields so far + remaining fields."""
    fields = [
        (1, "Name", d.get("name")),
        (2, "Country", d.get("country")),
        (3, "City", d.get("city")),
        (4, "Area", d.get("area") if d.get("area_answered") else None),
        (5, "Address", d.get("address") if d.get("address_answered") else None),
        (6, "Manager", d.get("manager") if d.get("manager_answered") else None),
        (7, "Timezone", d.get("timezone")),
        (8, "DST", str(d.get("is_dst_applied", False)) if d.get("is_dst_answered") else None),
    ]

    lines: List[str] = []
    for step_num, label, value in fields:
        if step_num < current_step and value is not None:
            display = value if value else "(skipped)"
            lines.append(f"  ✓ {label}: {display}")
        elif step_num < current_step:
            lines.append(f"  ✓ {label}: (skipped)")
        elif step_num == current_step:
            lines.append(f"  → {label}: ...")
        else:
            lines.append(f"  ○ {label}")

    return "\n".join(lines)


def _wizard_prompt(wiz: WizardState) -> str:
    d = wiz.draft
    step = wiz.step

    if wiz.status == "awaiting_confirmation":
        return (
            "Please review the office details below and reply **confirm** to create it.\n\n"
            + _summarize_draft(d)
        )

    # progress = f"\n\n**Progress:**\n{_progress_summary(d, step)}"

    if step == 1:
        return (
            f"Step 1/{TOTAL_STEPS} — Office name\n"
            "Provide the office name.\n"
            "Example: Cairo HQ"
            # + progress
        )
    if step == 2:
        return (
            f"Step 2/{TOTAL_STEPS} — Country\n"
            "Provide the country where this office is located.\n"
            "Example: Egypt"
            # + progress
        )
    if step == 3:
        return (
            f"Step 3/{TOTAL_STEPS} — City\n"
            "Provide the city where this office is located.\n"
            "Example: Cairo"
            # + progress
        )
    if step == 4:
        return (
            f"Step 4/{TOTAL_STEPS} — Area (optional)\n"
            "Provide the area/district, or type **skip** to continue without one.\n"
            "Example: Maadi"
            # + progress
        )
    if step == 5:
        return (
            f"Step 5/{TOTAL_STEPS} — Address (optional)\n"
            "Provide the full street address, or type **skip** to continue without one.\n"
            "Example: 123 Nile Street, Building 5"
            # + progress
        )
    if step == 6:
        return (
            f"Step 6/{TOTAL_STEPS} — Manager (optional)\n"
            "Provide the manager name, or type **skip** to continue without one.\n"
            "Example: Ahmed Hassan"
        )
    if step == 7:
        return (
            f"Step 7/{TOTAL_STEPS} — Timezone\n"
            "Provide the timezone for this office.\n"
            "Example: Africa/Cairo, America/New_York, Europe/London, UTC+2"
        )
    if step == 8:
        return (
            f"Step 8/{TOTAL_STEPS} — Daylight Saving Time\n"
            "Should daylight saving time (DST) be applied for this office?\n"
            "Reply **yes** to enable or **no** to disable."
        )
    return f"Step {step}/{TOTAL_STEPS}"


def _summarize_draft(d: Dict[str, Any]) -> str:
    lines = [
        f"- **Name**: {d.get('name', '—')}",
        f"- **Country**: {d.get('country', '—')}",
        f"- **City**: {d.get('city', '—')}",
        f"- **Area**: {d.get('area') or '(none)'}",
        f"- **Address**: {d.get('address') or '(none)'}",
        f"- **Manager**: {d.get('manager') or '(none)'}",
        f"- **Timezone**: {d.get('timezone', '—')}",
        f"- **Daylight Saving Time**: {'Enabled' if d.get('is_dst_applied') else 'Disabled'}",
    ]
    return "\n".join(lines)


# ── Apply user text to wizard ──────────────────────────────────────

def _apply_user_text(llm: LLMService, *, wiz: WizardState, user_text: str) -> WizardState:
    definition = _office_wizard_definition()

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

def _build_create_office_payload(draft: Dict[str, Any]) -> Dict[str, Any]:
    manager_name = draft.get("manager") or ""
    manager = {"id": "", "name": manager_name} if manager_name else None
    return {
        "address": draft.get("address") or "",
        "area": draft.get("area") or "",
        "city": draft.get("city", ""),
        "country": draft.get("country", ""),
        "image": None,
        "isDSTApplied": bool(draft.get("is_dst_applied", False)),
        "manager": manager,
        "name": draft.get("name", ""),
        "timeZone": draft.get("timezone", ""),
    }


def _create_office_via_api(
    *,
    draft: Dict[str, Any],
    bearer_token: Optional[str],
    workplan_api_base_url: str,
) -> Dict[str, Any]:
    payload = _build_create_office_payload(draft)
    client = WorkplanApiClient(
        base_url=workplan_api_base_url,
        client_id="GEMPR_ADMIN_WEB_PORTAL",
        timeout_seconds=10,
        max_retries=3,
    )
    return client.create_office(payload=payload, bearer_token=bearer_token)


# ── Main entry point ───────────────────────────────────────────────

def handle_add_office_agent(
    *,
    llm: LLMService,
    memory: Dict[str, Any],
    user_text: str,
    authorization: Optional[str] = None,
    workplan_api_base_url: Optional[str] = None,
) -> Tuple[Dict[str, Any], str, List[str], bool, Optional[Dict[str, Any]]]:
    """
    Add Office mini-wizard.

    Returns: (memory, prompt, missing_fields, done, created_office)
    """
    memory, wiz = _ensure_wiz(memory)

    # ── Question detection: reroute signal ──────────────────────────
    if user_text.strip() and wiz.step >= 1 and _is_question(llm, user_text):
        prompt = (
            "It looks like you're asking a question. "
            "I'll route this to the knowledge assistant.\n\n"
            "When you're ready to continue adding the office, just provide the requested information."
        )
        memory = _set_wiz(memory, wiz)
        definition = _office_wizard_definition()
        st = definition.step_def(wiz.step)
        missing = step_missing(wiz.draft, st) if st else []
        return memory, prompt, missing, False, None

    # ── Confirmation step ───────────────────────────────────────────
    if wiz.status == "awaiting_confirmation":
        t = (user_text or "").strip().lower()
        if t in {"confirm", "yes", "y", "ok", "sure", "go ahead", "create", "create it"}:
            # Call API
            if workplan_api_base_url:
                try:
                    token = (authorization or "").strip() or None
                    result = _create_office_via_api(
                        draft=wiz.draft,
                        bearer_token=token,
                        workplan_api_base_url=workplan_api_base_url,
                    )
                    r = result if isinstance(result, dict) else {}
                    created = {
                        "id": r.get("id") or r.get("content", {}).get("data", {}).get("id", ""),
                        "name": wiz.draft.get("name", ""),
                        "raw_response": result,
                    }
                    wiz.status = "completed"
                    memory = _set_wiz(memory, wiz)
                    return (
                        memory,
                        f"Office **{wiz.draft.get('name')}** created successfully.",
                        [],
                        True,
                        created,
                    )
                except Exception as exc:
                    wiz.status = "in_progress"
                    memory = _set_wiz(memory, wiz)
                    return memory, f"Failed to create office: {exc}", [], False, None
            else:
                # No API URL — return stub (testing / handoff mode)
                created = {"id": "", "name": wiz.draft.get("name", "")}
                wiz.status = "completed"
                memory = _set_wiz(memory, wiz)
                return (
                    memory,
                    f"Office **{wiz.draft.get('name')}** added (no API configured).",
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

    definition = _office_wizard_definition()
    st = definition.step_def(wiz.step)
    missing = step_missing(wiz.draft, st) if st and wiz.status in {"in_progress", "not_started"} else []

    prompt = _wizard_prompt(wiz)
    done = wiz.status == "completed"

    return memory, prompt, missing, done, None
