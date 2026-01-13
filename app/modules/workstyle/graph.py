from __future__ import annotations

from langgraph.graph import StateGraph, START, END

from app.llm.service import LLMService
<<<<<<< HEAD
from app.orchestrator.contracts import WorkstyleDecision, WorkstyleCommand
from app.orchestrator.state import OrchestratorState, audit_event
from app.memory.merge import deep_merge
from app.orchestrator.state import state_get

from app.modules.workstyle.subagents.workplan import make_workplan_subagent_node
from app.modules.workstyle.subagents.shift import shift_subagent_node
from app.modules.workstyle.contracts import WorkstyleConfirmationDecision

from typing import Any, Dict
=======
from app.orchestrator.contracts import WorkstyleDecision, WorkstyleCommand, ResultEnvelope
from app.orchestrator.state import OrchestratorState, audit_event
from app.memory.manager import is_affirmative, is_negative
from app.memory.merge import deep_merge

from app.modules.workstyle.subagents.workplan import make_workplan_subagent_node
from app.modules.workstyle.subagents.shift import shift_subagent_node
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3


WORKSTYLE_CLASSIFIER_PROMPT = """
You are a Workstyle classifier for GeoInTime.

You must choose one:
- workplan: fixed hours from-to, NOT allowed to cross midnight.
- shift: flexible working hours; CAN be at midnight and can cross midnight.

Decide based on user constraints:
- If user mentions overnight, midnight, night shift, rotating shifts, cross-day schedule -> choose shift.
- If user mentions fixed daily hours (e.g., 9 to 5) and explicitly not overnight -> choose workplan.
- If unclear, choose the best fit but set needs_clarification=true.
<<<<<<< HEAD
- Even If the user mentioned "workplan" but the constraints clearly indicate shift, choose shift and vice versa.
- If the user request is ambiguous, choose workplan.
=======
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3

Return ONLY JSON:
{
  "workstyle_type": "workplan" | "shift",
  "confidence": 0..1,
  "needs_clarification": boolean,
  "rationale": "short reason"
}
""".strip()


<<<<<<< HEAD
WORKSTYLE_CONFIRMATION_PROMPT = """You are a confirmation interpreter for a workstyle wizard.

Context:
- The system previously proposed a workstyle type for the user: proposed_type.
- The user is responding with free text.

Your job:
- Decide if the user confirms proceeding, cancels, or overrides the type.
- The user may respond with:
  - explicit confirmation (e.g., "yes", "confirm", "ok", "go ahead")
  - explicit cancellation (e.g., "no", "cancel", "stop")
  - direct type selection (e.g., "workplan", "shift") -> this should confirm and set chosen_type accordingly
  - ambiguous text -> needs_clarification true
  - a help/documentation question -> is_help_question true

Rules:
- If user clearly indicates "workplan" or "shift", treat it as confirmed and set chosen_type accordingly.
- If user clearly confirms without selecting type, set confirmed true and chosen_type null.
- If user clearly cancels, set cancelled true.
- If user message is a help question, set is_help_question true and do not confirm/cancel.
- If unclear, set needs_clarification true.

IMPORTANT:
- Do NOT treat arbitrary text (like office names, workplan names, schedules) as confirmation.
- Only set confirmed=true if the user explicitly confirms (confirm/yes/ok/go ahead) OR explicitly selects a type (workplan/shift).
- If the user provides unrelated info, set needs_clarification=true.

Return ONLY JSON matching the schema.
"""


=======
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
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
<<<<<<< HEAD
=======
                # fallthrough to LLM classification
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
                pass

        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = WorkstyleCommand.model_validate(cmd_dict)

        llm_res, decision = llm.infer_structured(
            system_prompt=WORKSTYLE_CLASSIFIER_PROMPT,
            user_prompt=f"User request: {cmd.user_text}",
            output_model=WorkstyleDecision,
        )

        if decision is None:
<<<<<<< HEAD
            decision = WorkstyleDecision(
                workstyle_type="workplan",
                confidence=0.0,
                needs_clarification=True,
                rationale="Classifier parse failed.",
            )

=======
            # Safe default: workplan, but ask clarification
            decision = WorkstyleDecision(workstyle_type="workplan", confidence=0.0, needs_clarification=True, rationale="Classifier parse failed.")

        # Persist the classifier decision in memory so a later confirmation step can reuse it.
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
        next_memory = deep_merge(state_memory, {"workstyle": {"decision": decision.model_dump()}})

        return {
            "workstyle_decision": decision.model_dump(),
            "state_memory": next_memory,
            "audit_log": [
<<<<<<< HEAD
                audit_event(
                    node,
                    "llm_decision",
                    {
                        "decision": decision.model_dump(),
                        "raw_text_sha256": llm_res.raw_text_sha256,
                        "parse_ok": llm_res.parse_ok,
                        "error": llm_res.error,
                    },
                    severity="info" if llm_res.parse_ok else "warning",
                )
            ],
        }

    def confirm_gate_node(state: OrchestratorState) -> Dict[str, Any]:
        node = "workstyle.confirm_gate"

        state_memory = state_get(state, "state_memory") or {}
        user_text = (state_get(state, "normalized_message") or "").strip()

        wiz = (state_memory.get("wizard") or {})
        wiz_status = wiz.get("status")
        wiz_scenario = str(wiz.get("scenario") or "")

        if wiz_status in {"in_progress", "awaiting_confirmation"} and wiz_scenario == "workplan.create":
            # Ensure workstyle state is consistent (optional but recommended)
            next_memory = deep_merge(
                state_memory,
                {
                    "workstyle": {
                        "pending_confirmation": False,
                        "confirmation": {"confirmed": True},
                        "chosen_type": "workplan",
                        "decision": {"workstyle_type": "workplan"},
                    }
                },
            )
            return {
                "state_memory": next_memory,
                "next_workstyle_node": "workstyle.workplan_subagent",
                "audit_log": [audit_event(node, "wizard_active_short_circuit", {"scenario": wiz_scenario})],
            }
        
        workstyle_mem = state_memory.get("workstyle") or {}

        # If already confirmed earlier, route directly.
        already_confirmed = bool((workstyle_mem.get("confirmation") or {}).get("confirmed"))
        chosen_type = workstyle_mem.get("chosen_type") or (workstyle_mem.get("decision") or {}).get("workstyle_type")
        if already_confirmed and chosen_type in ("workplan", "shift"):
            next_node = "workstyle.workplan_subagent" if chosen_type == "workplan" else "workstyle.shift_subagent"
            return {
                "next_workstyle_node": next_node,
                "audit_log": [audit_event(node, "already_confirmed_routing", {"chosen_type": chosen_type})],
            }

        pending = bool(workstyle_mem.get("pending_confirmation"))

        proposed_type = (
            workstyle_mem.get("proposed_type")
            or (workstyle_mem.get("decision") or {}).get("workstyle_type")
            or (state.get("workstyle_decision") or {}).get("workstyle_type")
            or "workplan"
        )
        if proposed_type not in ("workplan", "shift"):
            proposed_type = "workplan"

        # IMPORTANT: if not pending, ALWAYS prompt (mandatory confirmation step).
        if not pending:
            next_memory = deep_merge(
                state_memory,
                {"workstyle": {"pending_confirmation": True, "proposed_type": proposed_type}},
            )
            return {
                "state_memory": next_memory,
                "response_text": (
                    f"It is detected that you chose to create **{proposed_type}**.\n"
                    "The options are:\n"
                    "- workplan: fixed hours from-to, not allowed to cross midnight.\n"
                    "- shift: flexible working hours; can be at midnight.\n"
                    "Reply with **workplan** or **shift** to choose, or say **confirm** to proceed."
                ),
                "next_workstyle_node": "__end__",
                "audit_log": [audit_event(node, "confirmation_requested", {"proposed_type": proposed_type})],
            }

        # From here onward: pending_confirmation=True, now interpret with LLM
        llm_res, decision = llm.infer_structured(
            system_prompt=WORKSTYLE_CONFIRMATION_PROMPT,
            user_prompt=f"proposed_type: {proposed_type}\nuser_message: {user_text}\n",
            output_model=WorkstyleConfirmationDecision,
        )

        events = [
            audit_event(
                node,
                "llm_confirmation_output",
                {
                    "raw_text_sha256": llm_res.raw_text_sha256,
                    "raw_text_preview": llm_res.raw_text[:400],
                    "parse_ok": llm_res.parse_ok,
                    "error": llm_res.error,
                    "proposed_type": proposed_type,
                },
                severity="info" if llm_res.parse_ok else "warning",
            )
        ]

        if decision is None:
            return {
                "response_text": (
                    f"It is detected that you chose to create **{proposed_type}**.\n"
                    "Reply with **workplan** or **shift** to choose, or say **confirm** to proceed."
                ),
                "next_workstyle_node": "__end__",
                "audit_log": events + [audit_event(node, "confirmation_parse_failed_reprompt", {})],
            }

        if decision.is_help_question:
            return {
                "next_workstyle_node": "__end__",
                "audit_log": events + [audit_event(node, "help_question_not_consumed", {})],
            }

        if decision.cancelled:
            next_memory = deep_merge(
                state_memory,
                {"workstyle": {"pending_confirmation": False, "confirmation": {"confirmed": False}, "chosen_type": None}},
            )
            return {
                "state_memory": next_memory,
                "response_text": "Okay — cancelled.",
                "next_workstyle_node": "__end__",
                "audit_log": events + [audit_event(node, "confirmation_cancelled", {})],
            }

        if decision.confirmed:
            final_type = decision.chosen_type or proposed_type
            if final_type not in ("workplan", "shift"):
                final_type = proposed_type
=======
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
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3

            next_memory = deep_merge(
                state_memory,
                {
                    "workstyle": {
<<<<<<< HEAD
                        "pending_confirmation": False,
                        "confirmation": {"confirmed": True},
                        "chosen_type": final_type,
                        "decision": {"workstyle_type": final_type},
                    }
                },
            )
            next_node = "workstyle.workplan_subagent" if final_type == "workplan" else "workstyle.shift_subagent"
            return {
                "state_memory": next_memory,
                "next_workstyle_node": next_node,
                "audit_log": events + [audit_event(node, "confirmation_accepted", {"chosen_type": final_type})],
            }

        # unclear => keep pending and re-ask
        return {
            "response_text": (
                f"It is detected that you chose to create **{proposed_type}**.\n"
                "Reply with **workplan** or **shift** to choose, or say **confirm** to proceed."
            ),
            "next_workstyle_node": "__end__",
            "audit_log": events + [audit_event(node, "confirmation_needs_clarification_reprompt", {})],
        }

    # This is where "choose workstyle branch" belongs: used by add_conditional_edges
    def choose_workstyle_branch(state: OrchestratorState) -> str:
=======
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
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
        nxt = state.get("next_workstyle_node") or "__end__"
        if nxt in ("workstyle.workplan_subagent", "workstyle.shift_subagent"):
            return nxt
        return END

    g.add_node("workstyle.classify", classify_workstyle)
<<<<<<< HEAD
    g.add_node("workstyle.confirm_gate", confirm_gate_node)
    g.add_node("workstyle.workplan_subagent", workplan_subagent_node)
=======
    g.add_node("workstyle.confirm_gate", confirm_gate)
    g.add_node("workstyle.workplan_subagent", make_workplan_subagent_node(llm))
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3
    g.add_node("workstyle.shift_subagent", shift_subagent_node)

    g.add_edge(START, "workstyle.classify")
    g.add_edge("workstyle.classify", "workstyle.confirm_gate")

<<<<<<< HEAD
    g.add_conditional_edges(
        "workstyle.confirm_gate",
        choose_workstyle_branch,
        {
            "workstyle.workplan_subagent": "workstyle.workplan_subagent",
            "workstyle.shift_subagent": "workstyle.shift_subagent",
            END: END,
        },
    )
=======
    g.add_conditional_edges("workstyle.confirm_gate", choose_subagent, {
        "workstyle.workplan_subagent": "workstyle.workplan_subagent",
        "workstyle.shift_subagent": "workstyle.shift_subagent",
        END: END,
    })
>>>>>>> d65b9fafe22049bf8e2fa782d25e6f91f7794da3

    g.add_edge("workstyle.workplan_subagent", END)
    g.add_edge("workstyle.shift_subagent", END)

    return g.compile()
