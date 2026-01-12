from __future__ import annotations

from typing import Dict, Any, Literal

from app.orchestrator.contracts import (
    CommandEnvelope,
    KnowledgeQueryCommand,
    WorkstyleCommandStub,
    Intent,
    ErrorResponse,
)
from app.orchestrator.state import OrchestratorState, audit_event, state_get


NextNode = Literal["workstyle_agent", "knowledge_assistant", "__end__"]


def dispatch_node(state: OrchestratorState) -> Dict[str, Any]:
    node = "dispatch"

    # If blocked earlier, end.
    if state_get(state, "error"):
        return {
            "next_node": "__end__",
            "audit_log": [audit_event(node, "ending_due_to_error", {})],
        }

    intent_dict = state_get(state, "intent") or {}
    try:
        intent = Intent.model_validate(intent_dict)
    except Exception as e:
        # Defensive: if somehow intent isn't valid, force safe module.
        intent = Intent(
            module="knowledge_assistant",
            action="query",
            sensitivity="read_only",
            confidence=0.0,
            needs_clarification=True,
        )
        return {
            "intent": intent.model_dump(),
            "next_node": "knowledge_assistant",
            "audit_log": [audit_event(node, "intent_invalid_in_dispatch", {"error": str(e)}, severity="warning")],
        }

    normalized = state_get(state, "normalized_message") or ""
    ctx = state_get(state, "context") or {}
    tool_policy = state_get(state, "tool_policy") or {"mode": "read_only"}

    # Command production (always populate)
    if intent.module == "knowledge_assistant" and intent.action == "query":
        cmd_payload = KnowledgeQueryCommand(query_text=normalized).model_dump()
    elif intent.module == "workstyle":
        # Stub: the payload exists now, fields added later.
        cmd_payload = WorkstyleCommandStub().model_dump()
    else:
        cmd_payload = KnowledgeQueryCommand(query_text=normalized).model_dump()

    command = CommandEnvelope(module=intent.module, action=intent.action, payload=cmd_payload).model_dump()

    # Guardrail: read-only by default unless permitted and approved.
    # Since workstyle is a write-sensitive module, require tool_policy.mode == "write" to proceed
    # (even though module is stubbed now, this enforces future safety).
    if intent.module == "workstyle" and tool_policy.get("mode") != "write":
        err = ErrorResponse(
            code="approval_required",
            message="workstyle actions require explicit approval before any write-capable execution.",
            details={"role": ctx.get("role"), "tool_policy": tool_policy},
        ).model_dump()
        return {
            "command": command,
            "error": err,
            "response_text": err["message"],
            "next_node": "__end__",
            "audit_log": [
                audit_event(node, "command_produced", {"command": command}),
                audit_event(node, "blocked_by_approval_guardrail", {"error": err}, severity="warning"),
            ],
        }

    # Choose next node for LangGraph conditional edge
    next_node: NextNode
    if intent.module == "workstyle":
        next_node = "workstyle_agent"
    else:
        next_node = "knowledge_assistant"

    return {
        "command": command,
        "next_node": next_node,
        "audit_log": [
            audit_event(node, "command_produced", {"command": command}),
            audit_event(node, "dispatch_routed", {"next_node": next_node, "intent": intent.model_dump()}),
        ],
    }
