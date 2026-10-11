from __future__ import annotations

from typing import Dict, Any

from app.llm.service import LLMService
from app.orchestrator.contracts import Intent, ValidationReport, ValidationIssue
from app.orchestrator.state import OrchestratorState, audit_event, state_get
from app.reporting.history import HISTORY_KEY


ROUTER_SYSTEM_PROMPT = """
You are the GeoInTime Orchestrator Router. your name is GeoAI.

Choose ONE module:
- workstyle: when the user asks to create/update/publish/manage a working arrangement such as schedules, shifts, fixed hours, rotations, staffing hours, work plans, or any workstyle setup for people/teams. Also when the user asks to add/create an office, branch, location, site, team, group, or department.
- tasks_analyzer: when the user asks analytical/reporting questions about their existing tasks or project progress — e.g. task status breakdowns, overall progress, overdue tasks, stale/no-activity tasks, workload, delivery risk. Also when the user asks to export / download / print / save the analytics answers of this conversation as a PDF or report (e.g. "export this as pdf", «صدّر التقرير PDF»). Always read_only.
- knowledge_assistant: everything else (Q&A, troubleshooting, usage guidance, conversation not requesting a workstyle setup or a task analysis).

Return ONLY JSON matching schema:
{
  "module": "workstyle" | "tasks_analyzer" | "knowledge_assistant" | "unknown",
  "action": "create" | "update" | "publish" | "query" | "none",
  "sensitivity": "read_only" | "write" | "restricted",
  "confidence": 0..1,
  "needs_clarification": boolean
}

If WIZARD_ACTIVE is true:
- Route to knowledge_assistant when the user is asking a question, requesting explanation/help, or asking about policies/how-to.
- Route to workstyle when the user is providing information that could fill the current wizard step (even if short, e.g. "Cairo HQ" or "Yes").
- If unsure, prefer knowledge_assistant only if the message is clearly a question; otherwise prefer workstyle to continue the wizard.

Rules:
- knowledge_assistant is ALWAYS read_only and action=query unless truly none.
- workstyle is typically write for create/update/publish.
- If unclear whether user wants a workstyle setup, choose knowledge_assistant with needs_clarification=true.

Return only JSON.
""".strip()


def _wizard_routing_context(state_memory: dict) -> str:
    wiz = (state_memory or {}).get("wizard") or {}
    if not wiz:
        return ""

    status = wiz.get("status")
    scenario = wiz.get("scenario")
    step = wiz.get("step")
    draft = wiz.get("draft") or {}

    if status not in ("in_progress", "awaiting_confirmation"):
        return ""

    # Only include what helps routing.
    return (
        "WIZARD_ACTIVE: true\n"
        f"SCENARIO: {scenario}\n"
        f"STEP: {step}\n"
        f"STATUS: {status}\n"
        f"DRAFT_KEYS: {sorted(list(draft.keys()))}\n"
        "ROUTING_RULE: If the user message is asking a question (how/what/why/explain) "
        "or requesting help/documentation, route to knowledge_assistant. "
        "If the user message provides data that fills the current step, route to workstyle.\n"
    )


def _analytics_history_context(state_memory: dict) -> str:
    """Tells the router that this conversation has analytics answers, so "export it" / "send me that as pdf" goes to
    tasks_analyzer (which holds the export) and not to the help center."""
    count = len(((state_memory or {}).get(HISTORY_KEY) or {}).get("entries") or [])
    if not count:
        return ""
    return (
        f"ANALYTICS_HISTORY: {count} answered analytics questions in this conversation\n"
        "ROUTING_RULE: If the user asks to export, download, print or save these answers/the report "
        "(e.g. as PDF), route to tasks_analyzer. A how-to question about exporting something in the product "
        "(e.g. the attendance sheet) is still knowledge_assistant.\n"
    )


def routing_node(state: OrchestratorState, llm: LLMService, module_registry) -> Dict[str, Any]:
    node = "routing"

    # If prior node blocked, skip
    if state_get(state, "error"):
        return {
            "audit_log": [audit_event(node, "skipped_due_to_error", {}, severity="warning")]
        }

    text = state_get(state, "normalized_message") or ""

    ctx = state_get(state, "context") or {}
    employer_id = str(ctx.get("employer_id") or "")
    user_id = str(ctx.get("user_id") or "")

    # --- Wizard-aware routing context (LLM decides help-center vs wizard answer) ---
    state_memory = state_get(state, "state_memory") or {}
    wiz = (state_memory.get("wizard") or {})
    workstyle_mem = (state_memory.get("workstyle") or {})

    # ── Active standalone agent (add_office / add_team) → force-route to workstyle ──
    standalone = (state_memory.get("standalone_agent") or {})
    active_standalone = standalone.get("active")
    if active_standalone in ("add_office", "add_team"):
        forced_intent = Intent(
            module="workstyle",
            action="create",
            sensitivity="write",
            confidence=1.0,
            needs_clarification=False,
        )
        return {
            "intent": forced_intent.model_dump(),
            "audit_log": [
                audit_event(node, "forced_route_standalone_agent", {
                    "agent": active_standalone,
                    "intent": forced_intent.model_dump(),
                }),
            ],
        }

    wizard_active = bool(
        wiz.get("status") in {"in_progress", "awaiting_confirmation"}
        and str(wiz.get("scenario") or "").split(".")[0] in {"workstyle", "workplan", "shift"}
    )
    pending_confirmation = bool(workstyle_mem.get("pending_confirmation"))

    wizard_ctx = ""
    if wizard_active or pending_confirmation:
        scenario = str(wiz.get("scenario") or "")
        step = wiz.get("step")
        status = wiz.get("status")
        draft = wiz.get("draft") or {}
        wizard_ctx = (
            "WIZARD_ACTIVE: true\n"
            f"PENDING_CONFIRMATION: {pending_confirmation}\n"
            f"SCENARIO: {scenario}\n"
            f"STEP: {step}\n"
            f"STATUS: {status}\n"
            f"DRAFT_KEYS: {sorted(list(draft.keys()))}\n"
            "ROUTING_RULE:\n"
            "- If the user message is a general question (help, explain, how/what/why, policy, documentation), "
            "route to knowledge_assistant.\n"
            "- If the user message provides information that could fill the current wizard step "
            "(even if short, e.g. an office name, a workplan name, yes/no confirmation), route to workstyle.\n"
            "- If unsure and WIZARD_ACTIVE is true, prefer workstyle unless the message is clearly a question.\n"
        )

    user_prompt = (
        f"{wizard_ctx}"
        f"{_analytics_history_context(state_memory)}"
        f"Employer: {employer_id}\nUser: {user_id}\n"
        f"User message:\n{text}"
    )

    llm_res, intent_obj = llm.infer_structured(
        system_prompt=ROUTER_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        output_model=Intent,
    )

    events = [
        audit_event(
            node,
            "llm_router_output",
            {
                "raw_text_sha256": llm_res.raw_text_sha256,
                "raw_text_preview": llm_res.raw_text[:400],
                "parse_ok": llm_res.parse_ok,
                "error": llm_res.error,
            },
            severity="info" if llm_res.parse_ok else "warning",
        )
    ]

    if intent_obj is None:
        # Safe fallback intent
        safe_intent = Intent(
            module="knowledge_assistant",
            action="query",
            sensitivity="read_only",
            confidence=0.0,
            needs_clarification=True,
        )
        vr = ValidationReport(
            ok=False,
            issues=[
                ValidationIssue(
                    code="router_parse_failed",
                    message=llm_res.error or "Router validation failed",
                    severity="warning",
                )
            ],
        )
        events.append(
            audit_event(
                node,
                "router_fallback_used",
                {"intent": safe_intent.model_dump()},
                "warning",
            )
        )
        return {
            "intent": safe_intent.model_dump(),
            "validation_report": vr.model_dump(),
            "audit_log": events,
        }

    # Enforce business guardrail: knowledge_assistant and tasks_analyzer are read-only
    if intent_obj.module in ("knowledge_assistant", "tasks_analyzer"):
        intent_obj.sensitivity = "read_only"

    return {
        "intent": intent_obj.model_dump(),
        "audit_log": events
        + [audit_event(node, "intent_validated", {"intent": intent_obj.model_dump()})],
    }
