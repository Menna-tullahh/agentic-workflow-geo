from __future__ import annotations

from typing import Dict, Any, Literal

from app.orchestrator.contracts import (
    CommandEnvelope,
    KnowledgeQueryCommand,
    TasksAnalyzerCommand,
    WorkstyleCommand,
    Intent,
)
from app.orchestrator.state import OrchestratorState, audit_event, state_get

NextNode = Literal["workstyle", "tasks_analyzer", "knowledge_assistant", "__end__"]


def dispatch_node(state: OrchestratorState) -> Dict[str, Any]:
    node = "dispatch"

    if state_get(state, "error"):
        return {
            "next_node": "__end__",
            "audit_log": [audit_event(node, "ending_due_to_error", {})],
        }

    intent_dict = state_get(state, "intent") or {}
    try:
        intent = Intent.model_validate(intent_dict)
    except Exception as e:
        # force safe
        intent = Intent(module="knowledge_assistant", action="query", sensitivity="read_only", confidence=0.0, needs_clarification=True)
        return {
            "intent": intent.model_dump(),
            "next_node": "knowledge_assistant",
            "audit_log": [audit_event(node, "intent_invalid_in_dispatch", {"error": str(e)}, severity="warning")],
        }

    normalized = state_get(state, "normalized_message") or ""

    if intent.module == "knowledge_assistant" and intent.action == "query":
        payload = KnowledgeQueryCommand(query_text=normalized).model_dump()
        next_node: NextNode = "knowledge_assistant"

    elif intent.module == "workstyle":
        # Confirmation is now handled via state memory. Keep the command schema
        # stable but do not require client-provided confirmation fields.
        payload = WorkstyleCommand(user_text=normalized).model_dump()
        next_node = "workstyle"

    elif intent.module == "tasks_analyzer":
        payload = TasksAnalyzerCommand(user_text=normalized).model_dump()
        next_node = "tasks_analyzer"

    else:
        payload = KnowledgeQueryCommand(query_text=normalized).model_dump()
        next_node = "knowledge_assistant"

    command = CommandEnvelope(module=intent.module, action=intent.action, payload=payload).model_dump()

    return {
        "command": command,
        "next_node": next_node,
        "audit_log": [
            audit_event(node, "command_produced", {"command": command}),
            audit_event(node, "dispatch_routed", {"next_node": next_node, "intent": intent.model_dump()}),
        ],
    }
