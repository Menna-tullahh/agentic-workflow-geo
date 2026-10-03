from __future__ import annotations

from typing import Any, Dict, List

from langgraph.graph import StateGraph, START, END

from app.integrations.employee_tasks.client import EmployeeTaskApiClient, TaskApiError, TaskRecord
from app.llm.service import LLMService
from app.orchestrator.contracts import ResultEnvelope, TasksAnalyzerCommand
from app.orchestrator.state import OrchestratorState, audit_event

from app.modules.tasks_analyzer.contracts import TaskAnalysisRouterDecision
from app.modules.tasks_analyzer.debug import render_query_preview
from app.modules.tasks_analyzer.prompts import TASKS_ANALYZER_ROUTER_PROMPT
from app.modules.tasks_analyzer.registry import ANALYSIS_REGISTRY
from app.modules.tasks_analyzer.scope import EmployeeScope, resolve_employee_scope

TASKS_TABLE = "tasks"
TASK_API_CLIENT_ID = "GEMPR_ADMIN_WEB_PORTAL"

NEEDS_CLARIFICATION_TEXT = (
    "I'm not fully sure what you'd like to know about your tasks. Are you asking about "
    "**status/progress** (current status breakdown, overall completion), or "
    "**overdue/stale** tasks (past due, or no recent activity)?"
)

ROUTER_PARSE_FAILED_TEXT = (
    "I couldn't quite understand your tasks question. You can ask about task "
    "status/progress, or overdue and stale tasks."
)

SCOPE_UNRESOLVED_TEXT = {
    "manager_team_lookup_not_configured": (
        "I can't pull a team-wide view yet — that lookup isn't wired up on my side. "
        "Ask me about a specific person's tasks, or check back once that's configured."
    ),
    "employee_name_lookup_not_configured": (
        "I can't look employees up by name yet — that's not wired up on my side yet."
    ),
}
SCOPE_UNRESOLVED_FALLBACK_TEXT = "I couldn't determine whose tasks to look at."


def build_graph(llm: LLMService, settings: Any = None):
    g = StateGraph(OrchestratorState)

    def classify_analysis(state: OrchestratorState) -> Dict[str, Any]:
        node = "tasks_analyzer.classify"

        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = TasksAnalyzerCommand.model_validate(cmd_dict)
        user_text = cmd.user_text

        llm_res, decision = llm.infer_structured(
            system_prompt=TASKS_ANALYZER_ROUTER_PROMPT,
            user_prompt=f"User request: {user_text}",
            output_model=TaskAnalysisRouterDecision,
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

        if decision is None:
            return {
                "response_text": ROUTER_PARSE_FAILED_TEXT,
                "next_tasks_analyzer_node": "__end__",
                "audit_log": events + [audit_event(node, "router_parse_failed", {}, severity="warning")],
            }

        if decision.needs_clarification:
            return {
                "response_text": NEEDS_CLARIFICATION_TEXT,
                "next_tasks_analyzer_node": "__end__",
                "audit_log": events
                + [audit_event(node, "needs_clarification", {"decision": decision.model_dump()})],
            }

        return {
            "tasks_analysis_decision": decision.model_dump(),
            "next_tasks_analyzer_node": f"tasks_analyzer.{decision.analysis_type}",
            "audit_log": events
            + [audit_event(node, "analysis_type_selected", {"decision": decision.model_dump()})],
        }

    def _fetch_tasks(scope: EmployeeScope, *, base_url: str, bearer_token: str | None) -> List[TaskRecord]:
        client = EmployeeTaskApiClient(base_url=base_url, client_id=TASK_API_CLIENT_ID)
        tasks: List[TaskRecord] = []
        for employee_id in scope.employee_ids:
            tasks.extend(client.list_tasks_by_assignee(employee_id=employee_id, bearer_token=bearer_token))
        return tasks

    def _make_analysis_node(analysis_key: str):
        spec = ANALYSIS_REGISTRY[analysis_key]

        def _node(state: OrchestratorState) -> Dict[str, Any]:
            node = f"tasks_analyzer.{analysis_key}"

            ctx = state.get("context") or {}
            role = str(ctx.get("role") or "")
            user_id = str(ctx.get("user_id") or "")
            bearer_token = (ctx.get("auth") or {}).get("authorization")
            employee_api_base_url = (ctx.get("integrations") or {}).get("employee_api_base_url") or getattr(
                settings, "employee_api_base_url", None
            )

            cmd_dict = (state.get("command") or {}).get("payload") or {}
            user_text = TasksAnalyzerCommand.model_validate(cmd_dict).user_text

            decision = TaskAnalysisRouterDecision.model_validate(state.get("tasks_analysis_decision") or {})

            events: list = []

            # --- resolve whose tasks this request may see ---
            scope = resolve_employee_scope(
                role=role,
                user_id=user_id,
                employee_name_filter=decision.filters.employee_name,
            )
            events.append(audit_event(node, "scope_resolved", {"scope": scope.__dict__}))

            if not scope.resolved:
                response_text = SCOPE_UNRESOLVED_TEXT.get(scope.reason or "", SCOPE_UNRESOLVED_FALLBACK_TEXT)
                result = ResultEnvelope(
                    ok=False,
                    message=f"tasks_analyzer_{analysis_key}_scope_unresolved",
                    data={"analysis_type": analysis_key, "scope": scope.__dict__},
                ).model_dump()
                return {
                    "result": result,
                    "response_text": response_text,
                    "audit_log": events + [audit_event(node, "scope_unresolved", {"reason": scope.reason}, severity="warning")],
                }

            # --- optional type-specific params ---
            params = None
            if spec.param_model is not None:
                llm_res, params = llm.infer_structured(
                    system_prompt=spec.param_prompt,
                    user_prompt=f"User request: {user_text}",
                    output_model=spec.param_model,
                )
                events.append(
                    audit_event(
                        node,
                        "llm_params_output",
                        {
                            "raw_text_sha256": llm_res.raw_text_sha256,
                            "parse_ok": llm_res.parse_ok,
                            "error": llm_res.error,
                        },
                        severity="info" if llm_res.parse_ok else "warning",
                    )
                )
                if params is None:
                    params = spec.param_model()

            query = spec.build_query(
                employee_ids=scope.employee_ids,
                filters=decision.filters,
                params=params,
                settings=settings,
            )
            events.append(audit_event(node, "query_built", {"query": query}))

            # --- fetch + compute ---
            try:
                tasks = _fetch_tasks(scope, base_url=employee_api_base_url, bearer_token=bearer_token)
            except TaskApiError as exc:
                result = ResultEnvelope(
                    ok=False,
                    message=f"tasks_analyzer_{analysis_key}_fetch_failed",
                    data={"analysis_type": analysis_key, "query": query, "error": str(exc)},
                ).model_dump()
                return {
                    "result": result,
                    "response_text": "I couldn't reach the tasks service just now. Please try again shortly.",
                    "audit_log": events + [audit_event(node, "fetch_failed", {"error": str(exc)}, severity="warning")],
                }

            facts = spec.compute_facts(tasks, query=query)

            result = ResultEnvelope(
                ok=True,
                message=f"tasks_analyzer_{analysis_key}_computed",
                data={
                    "analysis_type": analysis_key,
                    "query": query,
                    "facts": facts,
                    "debug": {
                        "routed_to": analysis_key,
                        "confidence": decision.confidence,
                        "rationale": decision.rationale,
                        "filters": decision.filters.model_dump(),
                        "params": params.model_dump() if params is not None else None,
                        "scope": scope.__dict__,
                        "fetched_task_count": len(tasks),
                        "query_preview": render_query_preview(table=TASKS_TABLE, query=query),
                    },
                },
            ).model_dump()

            return {
                "result": result,
                "response_text": f"Preparing your {analysis_key.replace('_', ' ')} report now.",
                "audit_log": events + [audit_event(node, "facts_computed", {"facts": facts})],
            }

        return _node

    g.add_node("tasks_analyzer.classify", classify_analysis)
    for key in ANALYSIS_REGISTRY:
        g.add_node(f"tasks_analyzer.{key}", _make_analysis_node(key))

    g.add_edge(START, "tasks_analyzer.classify")

    def choose_analysis_branch(state: OrchestratorState) -> str:
        nxt = state.get("next_tasks_analyzer_node") or "__end__"
        if nxt in {f"tasks_analyzer.{key}" for key in ANALYSIS_REGISTRY}:
            return nxt
        return END

    g.add_conditional_edges(
        "tasks_analyzer.classify",
        choose_analysis_branch,
        {**{f"tasks_analyzer.{key}": f"tasks_analyzer.{key}" for key in ANALYSIS_REGISTRY}, END: END},
    )

    for key in ANALYSIS_REGISTRY:
        g.add_edge(f"tasks_analyzer.{key}", END)

    return g.compile()
