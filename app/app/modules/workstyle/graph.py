from __future__ import annotations

from langgraph.graph import StateGraph, START, END

from app.llm.service import LLMService
from app.orchestrator.contracts import WorkstyleDecision, WorkstyleCommand, ResultEnvelope
from app.orchestrator.state import OrchestratorState, audit_event
from app.memory.manager import is_affirmative, is_negative
from app.memory.merge import deep_merge

from app.modules.workstyle.subagents.workplan import make_workplan_subagent_node
from app.modules.workstyle.subagents.shift import shift_subagent_node


WORKSTYLE_CLASSIFIER_PROMPT = """
You are a Workstyle classifier for GeoInTime.

You must choose one:
- workplan: fixed hours from-to, NOT allowed to cross midnight.
- shift: flexible working hours; CAN be at midnight and can cross midnight.

Decide based on user constraints:
- If user mentions overnight, midnight, night shift, rotating shifts, cross-day schedule -> choose shift.
- If user mentions fixed daily hours (e.g., 9 to 5) and explicitly not overnight -> choose workplan.
- If unclear, choose the best fit but set needs_clarification=true.

Return ONLY JSON:
{
  "workstyle_type": "workplan" | "shift",
  "confidence": 0..1,
  "needs_clarification": boolean,
  "rationale": "short reason"
}
""".strip()


def build_graph(llm: LLMService):
    g = StateGraph(OrchestratorState)

    # Subagents that need the module LLM instance are created as closures.
    workplan_subagent_node = make_workplan_subagent_node(llm)

    def classify_workstyle(state: OrchestratorState) -> dict:
        node = "workstyle.classify"

        state_memory = state.get("state_memory") or {}
        pending_ws = (state_memory.get("workstyle") or {}).get("pending_confirmation")
        stored_decision = (state_memory.get("workstyle") or {}).get("decision")

        if pending_ws and stored_decision:
            try:
                decision = WorkstyleDecision.model_validate(stored_decision)
                return {
                    "workstyle_decision": decision.model_dump(),
                    "audit_log": [audit_event(node, "reused_pending_decision", {"decision": decision.model_dump()})],
                }
            except Exception:
                # fallthrough to LLM classification
                pass

        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = WorkstyleCommand.model_validate(cmd_dict)

        llm_res, decision = llm.infer_structured(
            system_prompt=WORKSTYLE_CLASSIFIER_PROMPT,
            user_prompt=f"User request: {cmd.user_text}",
            output_model=WorkstyleDecision,
        )

        if decision is None:
            # Safe default: workplan, but ask clarification
            decision = WorkstyleDecision(workstyle_type="workplan", confidence=0.0, needs_clarification=True, rationale="Classifier parse failed.")

        # Persist the classifier decision in memory so a later confirmation step can reuse it.
        next_memory = deep_merge(state_memory, {"workstyle": {"decision": decision.model_dump()}})

        return {
            "workstyle_decision": decision.model_dump(),
            "state_memory": next_memory,
            "audit_log": [
                audit_event(node, "llm_decision", {
                    "decision": decision.model_dump(),
                    "raw_text_sha256": llm_res.raw_text_sha256,
                    "parse_ok": llm_res.parse_ok,
                    "error": llm_res.error,
                }, severity="info" if llm_res.parse_ok else "warning")
            ],
        }

    def confirm_gate(state: OrchestratorState) -> dict:
        node = "workstyle.confirm_gate"

        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = WorkstyleCommand.model_validate(cmd_dict)

        decision_dict = state.get("workstyle_decision") or {}
        try:
            decision = WorkstyleDecision.model_validate(decision_dict)
        except Exception:
            # safe fallback if classify step didn't produce a decision
            decision = WorkstyleDecision(
                workstyle_type="workplan",
                confidence=0.0,
                needs_clarification=True,
                rationale="Missing decision; defaulted safely."
            )

        state_memory = state.get("state_memory") or {}
        ws_mem = state_memory.get("workstyle") or {}
        conf_mem = ws_mem.get("confirmation") or {}

        # Memory-based confirmation (preferred)
        confirmed = bool(conf_mem.get("confirmed"))
        user_selection = conf_mem.get("selection")

        # If a confirmation is pending, accept a plain-text "yes/no" answer.
        if not confirmed and bool(ws_mem.get("pending_confirmation")):
            if is_affirmative(cmd.user_text):
                confirmed = True
            elif is_negative(cmd.user_text):
                # User rejected; clear pending state and stop.
                next_memory = deep_merge(state_memory, {"workstyle": {"pending_confirmation": False, "confirmation": {"confirmed": False}}})
                result = ResultEnvelope(ok=True, message="workstyle_cancelled", data={}).model_dump()
                return {
                    "result": result,
                    "response_text": "Understood. I cancelled the workstyle setup. If you want to start again, tell me what workstyle you want to create.",
                    "state_memory": next_memory,
                    "next_workstyle_node": "__end__",
                    "audit_log": [audit_event(node, "confirmation_rejected", {})],
                }

        # Bridge (backwards compatibility): if the client still passes confirmation,
        # allow it to override memory *only if memory is empty*.
        if not conf_mem and (cmd.confirmation.confirmed or cmd.confirmation.selection):
            confirmed = cmd.confirmation.confirmed
            user_selection = cmd.confirmation.selection

        chosen_type = user_selection or decision.workstyle_type

        # If not confirmed: ask for confirmation and STOP here (END).
        if not confirmed:
            workplan_desc = "Workplan: fixed daily hours from–to and cannot cross midnight."
            shift_desc = "Shift: flexible working hours and can be scheduled at midnight / can cross midnight."

            response = (
                f"We classified your request as a '{chosen_type}'.\n\n"
                f"{workplan_desc}\n{shift_desc}\n\n"
                "Please confirm to proceed by replying with one of the following:\n"
                "- 'yes' / 'confirm' (proceed with the proposed type)\n"
                "- 'workplan' or 'shift' (to override the type and proceed)\n"
                "- 'no' (cancel)"
            )

            result = ResultEnvelope(
                ok=True,
                message="workstyle_confirmation_required",
                data={
                    "proposed_type": chosen_type,
                    "model_decision": decision.model_dump(),
                    "how_to_confirm": {
                        "reply_examples": ["yes", "confirm", "shift", "workplan", "no"]
                    },
                },
            ).model_dump()

            next_memory = deep_merge(
                state_memory,
                {
                    "workstyle": {
                        "pending_confirmation": True,
                        "proposed_type": chosen_type,
                        "confirmation": {"confirmed": False, "selection": user_selection},
                    }
                },
            )

            return {
                "result": result,
                "response_text": response,
                "state_memory": next_memory,
                "next_workstyle_node": "__end__",  # stop until user confirms
                "audit_log": [audit_event(node, "confirmation_requested", {"proposed_type": chosen_type})],
            }

        # Confirmed: route to chosen subagent
        next_node = "workstyle.workplan_subagent" if chosen_type == "workplan" else "workstyle.shift_subagent"

        next_memory = deep_merge(
            state_memory,
            {
                "workstyle": {
                    "pending_confirmation": False,
                    "confirmation": {"confirmed": True, "selection": chosen_type},
                    "chosen_type": chosen_type,
                }
            },
        )

        return {
            "next_workstyle_node": next_node,
            "state_memory": next_memory,
            "audit_log": [
                audit_event(node, "confirmation_received", {"confirmed": True, "chosen_type": chosen_type}),
                audit_event(node, "routed_to_subagent", {"next": next_node}),
            ],
        }

    def choose_subagent(state: OrchestratorState) -> str:
        nxt = state.get("next_workstyle_node") or "__end__"
        if nxt in ("workstyle.workplan_subagent", "workstyle.shift_subagent"):
            return nxt
        return END

    g.add_node("workstyle.classify", classify_workstyle)
    g.add_node("workstyle.confirm_gate", confirm_gate)
    g.add_node("workstyle.workplan_subagent", make_workplan_subagent_node(llm))
    g.add_node("workstyle.shift_subagent", shift_subagent_node)

    g.add_edge(START, "workstyle.classify")
    g.add_edge("workstyle.classify", "workstyle.confirm_gate")

    g.add_conditional_edges("workstyle.confirm_gate", choose_subagent, {
        "workstyle.workplan_subagent": "workstyle.workplan_subagent",
        "workstyle.shift_subagent": "workstyle.shift_subagent",
        END: END,
    })

    g.add_edge("workstyle.workplan_subagent", END)
    g.add_edge("workstyle.shift_subagent", END)

    return g.compile()
