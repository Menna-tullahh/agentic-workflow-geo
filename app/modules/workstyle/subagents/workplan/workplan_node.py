from __future__ import annotations

import uuid
from typing import Any, Callable, Dict, Tuple

from app.llm.service import LLMService
from app.memory.merge import deep_merge
from app.memory.wizard import set_wizard
from app.orchestrator.contracts import ResultEnvelope, WorkstyleCommand
from app.orchestrator.state import OrchestratorState, audit_event

from app.modules.workstyle.subagents.workplan.workplan_wizard import handle_workplan_wizard
from app.modules.workstyle.subagents.add_office.agent import handle_add_office_agent


def _create_workplan_stub(*, draft: Dict[str, Any]) -> Dict[str, Any]:
    """Temporary create action.

    Storage/DB integration is intentionally deferred.
    """

    return {
        "workplan_id": str(uuid.uuid4()),
        "draft": draft,
    }


def make_workplan_subagent_node(llm: LLMService) -> Callable[[OrchestratorState], Dict[str, Any]]:
    """Factory so the subagent can reuse the Workstyle module LLM instance."""

    def workplan_subagent_node(state: OrchestratorState) -> Dict[str, Any]:
        node = "workstyle.workplan_subagent"

        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = WorkstyleCommand.model_validate(cmd_dict)
        user_text = cmd.user_text

        state_memory = state.get("state_memory") or {}

        ctx = state.get("context") or {}
        authorization = ((ctx.get("auth") or {}).get("authorization")) 

        integrations = (ctx.get("integrations") or {})
        workplan_api_base_url = integrations.get("workplan_api_base_url")
        # workplan_offices_path = integrations.get("workplan_offices_path")
        # office_match_min_ratio = integrations.get("office_match_min_ratio")

        workstyle_mem = state_memory.get("workstyle") or {}
        if workstyle_mem.get("just_confirmed") is True:
            # Do not let the confirmation message fill wizard steps.
            user_text = ""

            # Clear the flag immediately
            state_memory = deep_merge(state_memory, {"workstyle": {"just_confirmed": False}})

        # User declined cancel — re-show current step without consuming their "no" as input.
        if state_memory.get("cancel_resumed"):
            user_text = ""
            state_memory = dict(state_memory)
            state_memory.pop("cancel_resumed", None)


        next_memory, wiz, prompt, missing = handle_workplan_wizard(
            llm,
            memory=state_memory,
            user_text=user_text,
            authorization=authorization,
            workplan_api_base_url=workplan_api_base_url
        )

        if wiz.draft.get("handoff_agent") == "add_office":
            ctx = state.get("context") or {}
            next_memory, add_prompt, add_missing, done, created = handle_add_office_agent(
                llm=llm,
                memory=next_memory,
                user_text=user_text,
                authorization=authorization,
                workplan_api_base_url=workplan_api_base_url,
            )

            # ✅ If still in Add Office flow, keep routing there
            if not done:
                result = ResultEnvelope(
                    ok=True,
                    message="add_office_required",
                    data={
                        "wizard": wiz.model_dump(),
                        "missing": add_missing,
                        # The add-office wizard keeps its own state; clients draw its step from it.
                        "add_office_wizard": next_memory.get("add_office_wizard"),
                    },
                ).model_dump()

                return {
                    "result": result,
                    "response_text": add_prompt,
                    "state_memory": next_memory,
                    "audit_log": [
                        audit_event(node, "handoff_to_add_office", {"reason": wiz.draft.get("handoff_reason")})
                    ],
                }

            # ✅ Add Office finished: write created office into workplan wizard draft
            if created:
                wiz.draft["office_id"] = created.get("id")
                wiz.draft["office_name"] = created.get("name") or created.get("id")

            # ✅ Clear handoff flags so we don't re-enter Add Office
            wiz.draft.pop("handoff_agent", None)
            wiz.draft.pop("handoff_reason", None)

            # ✅ (Optional but recommended) clear add-office session state in memory
            next_memory.pop("add_office_state", None)

            # Persist wizard changes
            next_memory = set_wizard(next_memory, wiz)

            # Resume workplan wizard immediately in the same request
            next_memory, wiz, prompt, missing = handle_workplan_wizard(
                llm,
                memory=next_memory,
                user_text="",  # nothing new; we just resumed with updated draft
                authorization=authorization,
                workplan_api_base_url=workplan_api_base_url,
            )

            result = ResultEnvelope(
                ok=True,
                message="workplan_wizard",
                data={
                    "wizard": wiz.model_dump(),
                    "missing": missing,
                },
            ).model_dump()

            return {
                "result": result,
                "response_text": prompt,
                "state_memory": next_memory,
                "audit_log": [
                    audit_event(node, "resume_workplan_after_add_office", {"office": created}),
                ],
            }



        # Wizard completed -> create (stub) and persist created payload.
        if wiz.status == "completed":
            created = _create_workplan_stub(draft=wiz.draft)
            next_memory = deep_merge(next_memory, {"workplan": {"last_created": created}})

            result = ResultEnvelope(
                ok=True,
                message="workplan_created",
                data={
                    "workplan": created,
                },
            ).model_dump()

            return {
                "result": result,
                "response_text": "Workplan created. You can create another one by saying 'create a workplan'.",
                "state_memory": next_memory,
                "audit_log": [
                    audit_event(node, "wizard_completed", {"scenario": wiz.scenario, "step": wiz.step}),
                    audit_event(node, "workplan_created_stub", {"workplan_id": created.get("workplan_id")}),
                ],
            }

        # Wizard cancelled
        # if wiz.status == "cancelled":
        #     result = ResultEnvelope(ok=True, message="workplan_wizard_cancelled", data={}).model_dump()
        #     return {
        #         "result": result,
        #         "response_text": prompt,
        #         "state_memory": next_memory,
        #         "audit_log": [audit_event(node, "wizard_cancelled", {"scenario": wiz.scenario})],
        #     }

        # Awaiting confirmation or still in progress
        msg = "workplan_wizard_confirmation_required" if wiz.status == "awaiting_confirmation" else "workplan_wizard_in_progress"

        result = ResultEnvelope(
            ok=True,
            message=msg,
            data={
                "wizard": wiz.model_dump(),
                "missing": missing,
            },
        ).model_dump()

        return {
            "result": result,
            "response_text": prompt,
            "state_memory": next_memory,
            "audit_log": [
                audit_event(
                    node,
                    "wizard_progress",
                    {
                        "scenario": wiz.scenario,
                        "step": wiz.step,
                        "status": wiz.status,
                        "missing": missing,
                    },
                )
            ],
        }

    return workplan_subagent_node
