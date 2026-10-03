from __future__ import annotations

from typing import Any, Callable, Dict

from app.llm.service import LLMService
from app.memory.merge import deep_merge
from app.orchestrator.contracts import ResultEnvelope, WorkstyleCommand
from app.orchestrator.state import OrchestratorState, audit_event

from app.modules.workstyle.subagents.shift.shift_wizard import handle_shift_wizard


def make_shift_subagent_node(llm: LLMService) -> Callable[[OrchestratorState], Dict[str, Any]]:
    def shift_subagent_node(state: OrchestratorState) -> Dict[str, Any]:
        node = "workstyle.shift_subagent"

        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = WorkstyleCommand.model_validate(cmd_dict)
        user_text = cmd.user_text

        state_memory = state.get("state_memory") or {}

        ctx = state.get("context") or {}
        authorization = ((ctx.get("auth") or {}).get("authorization"))

        integrations = (ctx.get("integrations") or {})
        workplan_api_base_url = integrations.get("workplan_api_base_url")
        employee_api_base_url = integrations.get("employee_api_base_url")
        shift_api_base_url = integrations.get("shift_api_base_url")


        workstyle_mem = state_memory.get("workstyle") or {}
        if workstyle_mem.get("just_confirmed") is True:
            user_text = ""
            state_memory = deep_merge(state_memory, {"workstyle": {"just_confirmed": False}})

        # User declined cancel — re-show current step without consuming their "no" as input.
        if state_memory.get("cancel_resumed"):
            user_text = ""
            state_memory = dict(state_memory)
            state_memory.pop("cancel_resumed", None)


        next_memory, wiz, prompt, missing = handle_shift_wizard(
            llm,
            memory=state_memory,
            user_text=user_text,
            authorization=authorization,
            employee_api_base_url=employee_api_base_url,
            shift_api_base_url=shift_api_base_url,
            workplan_api_base_url=workplan_api_base_url,
        )

        # Completed
        if wiz.status == "completed":
            created = wiz.draft.get("created_shift") or {}
            next_memory = deep_merge(next_memory, {"shift": {"last_created": created}})

            result = ResultEnvelope(ok=True, message="shift_created", data={"shift": created}).model_dump()
            return {
                "result": result,
                "response_text": "Shift created. You can create another one by saying 'create a shift'.",
                "state_memory": next_memory,
                "audit_log": [
                    audit_event(node, "wizard_completed", {"scenario": wiz.scenario, "step": wiz.step}),
                    audit_event(node, "shift_created", {"has_response": bool(created)}),
                ],
            }

        # Cancelled
        # if wiz.status == "cancelled":
        #     result = ResultEnvelope(ok=True, message="shift_wizard_cancelled", data={}).model_dump()
        #     return {
        #         "result": result,
        #         "response_text": prompt,
        #         "state_memory": next_memory,
        #         "audit_log": [audit_event(node, "wizard_cancelled", {"scenario": wiz.scenario})],
        #     }

        # In progress / awaiting confirmation
        msg = "shift_wizard_confirmation_required" if wiz.status == "awaiting_confirmation" else "shift_wizard_in_progress"
        result = ResultEnvelope(
            ok=True,
            message=msg,
            data={"wizard": wiz.model_dump(), "missing": missing},
        ).model_dump()

        return {
            "result": result,
            "response_text": prompt,
            "state_memory": next_memory,
            "audit_log": [
                audit_event(node, "wizard_progress", {"scenario": wiz.scenario, "step": wiz.step, "status": wiz.status, "missing": missing})
            ],
        }

    return shift_subagent_node
