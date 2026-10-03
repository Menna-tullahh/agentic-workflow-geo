from __future__ import annotations

from langgraph.graph import StateGraph, START, END

from app.core.config import Settings
from app.llm.service import LLMService
from app.orchestrator.module_registry import ModuleRegistry
from app.orchestrator.policies import PolicyEngine
from app.orchestrator.state import OrchestratorState
from app.orchestrator.contracts import Intent

from app.orchestrator.nodes.intake import guarded_intake_node
from app.orchestrator.nodes.authz_guardrails import authz_guardrails_node
from app.orchestrator.nodes.routing import routing_node
from app.orchestrator.nodes.dispatch import dispatch_node


def build_orchestrator(settings: Settings, module_registry: ModuleRegistry):
    policy = PolicyEngine()
    llm = LLMService(
        api_key=settings.openai_api_key,
        model=settings.openai_model,
        prefer_responses_parse=settings.openai_prefer_responses_parse,
    )

    builder = StateGraph(OrchestratorState)

    builder.add_node("guarded_intake", guarded_intake_node)
    builder.add_node("authz_guardrails", lambda s: authz_guardrails_node(s, policy=policy))
    builder.add_node("routing", lambda s: routing_node(s, llm=llm, module_registry=module_registry))
    builder.add_node("dispatch", dispatch_node)

    # Module execution nodes: thin wrappers around registry runners
    def run_knowledge_assistant(state: OrchestratorState) -> dict:
        return module_registry.get("knowledge_assistant")(state)

    def run_workstyle(state: OrchestratorState) -> dict:
        return module_registry.get("workstyle")(state)

    def run_tasks_analyzer(state: OrchestratorState) -> dict:
        return module_registry.get("tasks_analyzer")(state)

    builder.add_node("knowledge_assistant", run_knowledge_assistant)
    builder.add_node("workstyle", run_workstyle)
    builder.add_node("tasks_analyzer", run_tasks_analyzer)

    builder.add_edge(START, "guarded_intake")
    builder.add_edge("guarded_intake", "authz_guardrails")
    builder.add_edge("authz_guardrails", "routing")
    builder.add_edge("routing", "dispatch")

    # def choose_next(state: OrchestratorState) -> str:
    #     nxt = state.get("next_node") or "__end__"
    #     if nxt == "knowledge_assistant":
    #         return "knowledge_assistant"
    #     if nxt == "workplan":
    #         return "workplan"
    #     return END

    
    def choose_next(state: OrchestratorState) -> str:
        intent_dict = state.get("intent") or {}
        try:
            intent = Intent.model_validate(intent_dict)
        except Exception:
            return END
        if intent.module == "workstyle":
            return "workstyle"
        if intent.module == "tasks_analyzer":
            return "tasks_analyzer"
        return "knowledge_assistant"

    builder.add_conditional_edges("dispatch", choose_next, {
        "knowledge_assistant": "knowledge_assistant",
        "workstyle": "workstyle",
        "tasks_analyzer": "tasks_analyzer",
        END: END,
    })

    builder.add_edge("knowledge_assistant", END)
    builder.add_edge("workstyle", END)
    builder.add_edge("tasks_analyzer", END)

    return builder.compile()
