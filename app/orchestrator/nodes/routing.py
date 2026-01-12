from __future__ import annotations

from typing import Dict, Any

from app.llm.service import LLMService
from app.orchestrator.contracts import Intent, ValidationReport, ValidationIssue
from app.orchestrator.state import OrchestratorState, audit_event, state_get


ROUTER_SYSTEM_PROMPT = """
You are the GeoInTime Orchestrator Router.

Choose ONE module:
- workstyle: when the user asks to create/update/publish/manage a working arrangement such as schedules, shifts, fixed hours, rotations, staffing hours, work plans, or any workstyle setup for people/teams.
- knowledge_assistant: everything else (Q&A, troubleshooting, usage guidance, conversation not requesting a workstyle setup).

Return ONLY JSON matching schema:
{
  "module": "workstyle" | "knowledge_assistant" | "unknown",
  "action": "create" | "update" | "publish" | "query" | "none",
  "sensitivity": "read_only" | "write" | "restricted",
  "confidence": 0..1,
  "needs_clarification": boolean
}

Rules:
- knowledge_assistant is ALWAYS read_only and action=query unless truly none.
- workstyle is typically write for create/update/publish.
- If unclear whether user wants a workstyle setup, choose knowledge_assistant with needs_clarification=true.

Return only JSON.
""".strip()




def routing_node(state: OrchestratorState, llm: LLMService, module_registry) -> Dict[str, Any]:
    node = "routing"

    # If prior node blocked, skip
    if state_get(state, "error"):
        return {
            "audit_log": [audit_event(node, "skipped_due_to_error", {}, severity="warning")]
        }

    text = state_get(state, "normalized_message") or ""

    ctx = state_get(state, "context") or {}
    org_id = str(ctx.get("org_id") or "")
    user_id = str(ctx.get("user_id") or "")


    state_memory = state_get(state, "state_memory") or {}
    wiz = state_memory.get("wizard") or {}
    pending_workstyle = bool(
        wiz.get("status") in {"in_progress", "awaiting_confirmation"}
        and str(wiz.get("scenario") or "").split(".")[0] in {"workstyle", "workplan"}
    ) or bool((state_memory.get("workstyle") or {}).get("pending_confirmation"))

    if pending_workstyle:
        forced = Intent(
            module="workstyle",
            action="create",
            sensitivity="write",
            confidence=0.99,
            needs_clarification=False,
        )
        return {
            "intent": forced.model_dump(),
            "audit_log": [
                audit_event(
                    node,
                    "routing_forced_by_state_memory",
                    {"pending_workstyle": True, "intent": forced.model_dump()},
                    severity="info",
                )
            ],
        }


    llm_res, intent_obj = llm.infer_structured(
        system_prompt=ROUTER_SYSTEM_PROMPT,
        user_prompt=f"Pending workstyle session: {pending_workstyle}\nUser request: {text}",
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
        vr = ValidationReport(ok=False, issues=[
            ValidationIssue(code="router_parse_failed", message=llm_res.error or "Router validation failed", severity="warning")
        ])
        events.append(audit_event(node, "router_fallback_used", {"intent": safe_intent.model_dump()},"warning"))
        return {
            "intent": safe_intent.model_dump(),
            "validation_report": vr.model_dump(),
            "audit_log": events,
        }

    # Enforce business guardrail: knowledge_assistant is read-only
    if intent_obj.module == "knowledge_assistant":
        intent_obj.sensitivity = "read_only"

    return {
        "intent": intent_obj.model_dump(),
        "audit_log": events + [audit_event(node, "intent_validated", {"intent": intent_obj.model_dump()})],
    }