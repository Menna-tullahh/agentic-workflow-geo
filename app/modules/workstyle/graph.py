from __future__ import annotations

import re
from langgraph.graph import StateGraph, START, END

from app.llm.service import LLMService
from app.modules.workstyle.subagents.workplan.workplan_node import make_workplan_subagent_node
from app.orchestrator.contracts import ResultEnvelope, WorkstyleDecision, WorkstyleCommand
from app.orchestrator.state import OrchestratorState, audit_event
from app.memory.merge import deep_merge
from app.orchestrator.state import state_get

from app.modules.workstyle.subagents.shift import make_shift_subagent_node
from app.modules.workstyle.subagents.add_office.agent import handle_add_office_agent
from app.modules.workstyle.subagents.add_team.agent import handle_add_team_agent
from app.modules.workstyle.contracts import WorkstyleConfirmationDecision
from app.modules.workstyle.cancel_utils import (
    is_cancel_intent,
    is_cancel_confirmed,
    is_cancel_declined,
    has_active_wizard,
    clear_all_wizard_state,
)
from app.memory.manager import is_affirmative

from typing import Any, Dict


WORKSTYLE_CLASSIFIER_PROMPT = """
You are a Workstyle classifier for GeoInTime. your name is GeoAI

You must choose one:
- workplan: fixed hours from-to, NOT allowed to cross midnight.
- shift: flexible working hours; CAN be at midnight and can cross midnight.

Decide based on user constraints:
- If user mentions overnight, midnight, night shift, rotating shifts, cross-day schedule -> choose shift.
- If user mentions fixed daily hours (e.g., 9 to 5) and explicitly not overnight -> choose workplan.
- If unclear, choose the best fit but set needs_clarification=true.
- Even If the user mentioned "workplan" but the constraints clearly indicate shift, choose shift and vice versa.
- If the user request is ambiguous, choose workplan.

Return ONLY JSON:
{
  "workstyle_type": "workplan" | "shift",
  "confidence": 0..1,
  "needs_clarification": boolean,
  "rationale": "short reason"
}
""".strip()

WORKSTYLE_CONFIRMATION_PROMPT = """You are a confirmation interpreter for a workstyle wizard. your name is GeoAI

Context:
- The system previously proposed a workstyle type for the user: proposed_type.
- The user is responding with free text.

Your job:
- Decide if the user confirms proceeding and/or selects the type explicitly.
- The user may respond with:
  - explicit confirmation (e.g., "yes", "confirm", "ok", "go ahead")
  - explicit type selection (e.g., "workplan", "shift")
  - type + style words:
      - "fixed workplan" => confirmed=true, chosen_type="workplan"
      - "flexible shift" => confirmed=true, chosen_type="shift"
      - "flexible workplan" still means workplan if they explicitly say workplan
      - "fixed shift" still means shift if they explicitly say shift
  - combined answers (e.g., "yes flexible shift", "ok fixed workplan") => confirmed=true, chosen_type accordingly
  - ambiguous/unrelated text => needs_clarification=true
  - a help/documentation question => is_help_question=true (do not confirm)

Rules:
- If user clearly indicates "workplan" or "shift", treat it as confirmed and set chosen_type accordingly.
- If user says "fixed" without a type, interpret as workplan ONLY if they also mention workplan; otherwise needs_clarification.
- If user says "flexible" without a type, interpret as shift ONLY if they also mention shift; otherwise needs_clarification.
- If user clearly confirms without selecting type, set confirmed=true and chosen_type=null.
- If the message is a help question, set is_help_question=true and do not confirm.
- Do NOT treat arbitrary text (like office names, plan names, schedules) as confirmation.

Return ONLY JSON matching WorkstyleConfirmationDecision.
""".strip()

_CANCEL_QUESTION = (
    "Are you sure you want to cancel?\n"
    "All progress will be deleted and **cannot be retrieved**.\n\n"
    "Reply **yes** to confirm cancellation, or **no** to continue."
)

_ADD_OFFICE_RE = re.compile(
    r"\b(add|create|new|register)\b.*\b(office|location|branch|site)\b",
    re.IGNORECASE,
)
_ADD_TEAM_RE = re.compile(
    r"\b(add|create|new|register)\b.*\b(team|group|department)\b",
    re.IGNORECASE,
)


def _detect_standalone_agent(user_text: str, state_memory: dict) -> str | None:
    """Return 'add_office', 'add_team', or None.

    Checks both active standalone sessions in state_memory and fresh user intent.
    """
    # 1. Active standalone session takes priority
    standalone = (state_memory.get("standalone_agent") or {})
    active = standalone.get("active")
    if active in ("add_office", "add_team"):
        return active

    # 2. Fresh intent from user text
    t = (user_text or "").strip()
    if _ADD_OFFICE_RE.search(t):
        return "add_office"
    if _ADD_TEAM_RE.search(t):
        return "add_team"

    return None


def build_graph(llm: LLMService):
    g = StateGraph(OrchestratorState)

    # Subagents that need the module LLM instance are created as closures.
    workplan_subagent_node = make_workplan_subagent_node(llm)
    shift_subagent_node = make_shift_subagent_node(llm)

    # ── Standalone add-office node ──────────────────────────────────
    def standalone_add_office_node(state: OrchestratorState) -> Dict[str, Any]:
        node = "workstyle.standalone_add_office"

        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = WorkstyleCommand.model_validate(cmd_dict)
        user_text = cmd.user_text

        state_memory = state.get("state_memory") or {}

        # User declined cancel — re-show current step without consuming their "no" as input.
        if state_memory.get("cancel_resumed"):
            user_text = ""
            state_memory = dict(state_memory)
            state_memory.pop("cancel_resumed", None)
        ctx = state.get("context") or {}
        authorization = ((ctx.get("auth") or {}).get("authorization"))
        integrations = ctx.get("integrations") or {}

        next_memory, prompt, missing, done, created = handle_add_office_agent(
            llm=llm,
            memory=state_memory,
            user_text=user_text,
            authorization=authorization,
            workplan_api_base_url=integrations.get("workplan_api_base_url"),
        )

        if not done:
            next_memory = deep_merge(next_memory, {"standalone_agent": {"active": "add_office"}})
            wiz_data = next_memory.get("add_office_wizard") or {}
            msg = "add_office_wizard_confirmation_required" if wiz_data.get("status") == "awaiting_confirmation" else "add_office_wizard_in_progress"
            result = ResultEnvelope(
                ok=True,
                message=msg,
                data={"wizard": wiz_data, "missing": missing},
            ).model_dump()
            return {
                "result": result,
                "response_text": prompt,
                "state_memory": next_memory,
                "audit_log": [audit_event(node, "standalone_add_office_in_progress", {})],
            }

        # Done — clear standalone session
        next_memory.pop("standalone_agent", None)
        next_memory.pop("add_office_state", None)

        result = ResultEnvelope(
            ok=True,
            message="add_office_created",
            data={"office": created},
        ).model_dump()
        return {
            "result": result,
            "response_text": prompt,
            "state_memory": next_memory,
            "audit_log": [audit_event(node, "standalone_add_office_done", {"created": created})],
        }

    # ── Standalone add-team node ────────────────────────────────────
    def standalone_add_team_node(state: OrchestratorState) -> Dict[str, Any]:
        node = "workstyle.standalone_add_team"

        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = WorkstyleCommand.model_validate(cmd_dict)
        user_text = cmd.user_text

        state_memory = state.get("state_memory") or {}

        # User declined cancel — re-show current step without consuming their "no" as input.
        if state_memory.get("cancel_resumed"):
            user_text = ""
            state_memory = dict(state_memory)
            state_memory.pop("cancel_resumed", None)
        ctx = state.get("context") or {}
        authorization = ((ctx.get("auth") or {}).get("authorization"))
        integrations = ctx.get("integrations") or {}

        next_memory, prompt, missing, done, created = handle_add_team_agent(
            llm=llm,
            memory=state_memory,
            user_text=user_text,
            employer_id=str(ctx.get("employer_id", "")),
            authorization=authorization,
            workplan_api_base_url=integrations.get("workplan_api_base_url"),
        )

        if not done:
            next_memory = deep_merge(next_memory, {"standalone_agent": {"active": "add_team"}})
            wiz_data = next_memory.get("add_team_wizard") or {}
            msg = "add_team_wizard_confirmation_required" if wiz_data.get("status") == "awaiting_confirmation" else "add_team_wizard_in_progress"
            result = ResultEnvelope(
                ok=True,
                message=msg,
                data={"wizard": wiz_data, "missing": missing},
            ).model_dump()
            return {
                "result": result,
                "response_text": prompt,
                "state_memory": next_memory,
                "audit_log": [audit_event(node, "standalone_add_team_in_progress", {})],
            }

        # Done — clear standalone session
        next_memory.pop("standalone_agent", None)
        next_memory.pop("add_team_state", None)

        result = ResultEnvelope(
            ok=True,
            message="add_team_created",
            data={"team": created},
        ).model_dump()
        return {
            "result": result,
            "response_text": prompt,
            "state_memory": next_memory,
            "audit_log": [audit_event(node, "standalone_add_team_done", {"created": created})],
        }

    def classify_workstyle(state: OrchestratorState) -> dict:
        node = "workstyle.classify"

        state_memory = state.get("state_memory") or {}
        cmd_dict = (state.get("command") or {}).get("payload") or {}
        cmd = WorkstyleCommand.model_validate(cmd_dict)
        user_text = cmd.user_text

        # ── Cancel confirmation pending ──────────────────────────────
        if state_memory.get("cancel_pending"):
            if is_cancel_confirmed(user_text):
                cleaned = clear_all_wizard_state(state_memory)
                return {
                    "result": ResultEnvelope(ok=True, message="workstyle_cancelled", data={}).model_dump(),
                    "state_memory": cleaned,
                    "response_text": (
                        "Your session has been cancelled. "
                        "All progress has been deleted and cannot be retrieved."
                    ),
                    "next_workstyle_node": "__end__",
                    "audit_log": [audit_event(node, "cancel_confirmed", {})],
                }
            elif is_cancel_declined(user_text):
                cleaned = dict(state_memory)
                cleaned.pop("cancel_pending", None)
                cleaned["cancel_resumed"] = True
                # Preserve standalone routing if one is active
                active_standalone = _detect_standalone_agent("", state_memory)
                result: Dict[str, Any] = {
                    "state_memory": cleaned,
                    "audit_log": [audit_event(node, "cancel_declined", {})],
                }
                if active_standalone:
                    result["next_workstyle_node"] = (
                        "workstyle.standalone_add_office"
                        if active_standalone == "add_office"
                        else "workstyle.standalone_add_team"
                    )
                return result
            elif is_cancel_intent(user_text):
                # Asked to cancel again: ask again.
                return {
                    "result": ResultEnvelope(ok=True, message="workstyle_cancel_pending", data={}).model_dump(),
                    "response_text": _CANCEL_QUESTION,
                    "next_workstyle_node": "__end__",
                    "audit_log": [audit_event(node, "cancel_intent_detected", {})],
                }
            else:
                # Neither yes nor no: the user moved on (answered a step, confirmed the review…).
                # Drop the pending cancel and handle the message normally, like a "no" without the re-prompt.
                cleaned = dict(state_memory)
                cleaned.pop("cancel_pending", None)
                return {
                    "state_memory": cleaned,
                    "audit_log": [audit_event(node, "cancel_abandoned", {})],
                }

        # ── Cancel intent detection ──────────────────────────────────
        if is_cancel_intent(user_text) and has_active_wizard(state_memory):
            next_memory = deep_merge(state_memory, {"cancel_pending": True})
            return {
                # Marker for clients that ask "cancel this setup?" with buttons (the web app).
                "result": ResultEnvelope(ok=True, message="workstyle_cancel_pending", data={}).model_dump(),
                "state_memory": next_memory,
                "response_text": _CANCEL_QUESTION,
                "next_workstyle_node": "__end__",
                "audit_log": [audit_event(node, "cancel_intent_detected", {})],
            }

        # ── Check for standalone add-office / add-team ──────────────
        standalone = _detect_standalone_agent(user_text, state_memory)
        if standalone:
            target_node = (
                "workstyle.standalone_add_office" if standalone == "add_office"
                else "workstyle.standalone_add_team"
            )
            return {
                "next_workstyle_node": target_node,
                "audit_log": [audit_event(node, "standalone_agent_detected", {"agent": standalone})],
            }

        # ── Normal workplan/shift classification ────────────────────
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
                pass

        llm_res, decision = llm.infer_structured(
            system_prompt=WORKSTYLE_CLASSIFIER_PROMPT,
            user_prompt=f"User request: {cmd.user_text}",
            output_model=WorkstyleDecision,
        )

        if decision is None:
            decision = WorkstyleDecision(
                workstyle_type="workplan",
                confidence=0.0,
                needs_clarification=True,
                rationale="Classifier parse failed.",
            )

        next_memory = deep_merge(state_memory, {"workstyle": {"decision": decision.model_dump()}})

        return {
            "workstyle_decision": decision.model_dump(),
            "state_memory": next_memory,
            "audit_log": [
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

        # ── If classify already answered (cancel asked / confirmed), stop: the wizard must not overwrite it ──
        next_ws = state.get("next_workstyle_node") or ""
        if next_ws == "__end__":
            return {"audit_log": [audit_event(node, "passthrough_end", {})]}

        # ── If classify already routed to a standalone agent, pass through ──
        if next_ws in ("workstyle.standalone_add_office", "workstyle.standalone_add_team"):
            return {
                "next_workstyle_node": next_ws,
                "audit_log": [audit_event(node, "passthrough_standalone", {"target": next_ws})],
            }

        state_memory = state_get(state, "state_memory") or {}
        user_text = (state_get(state, "normalized_message") or "").strip()

        wiz = (state_memory.get("wizard") or {})
        wiz_status = wiz.get("status")
        wiz_scenario = str(wiz.get("scenario") or "")

        if wiz_status in {"in_progress", "awaiting_confirmation"} and wiz_scenario in {"workplan.create", "shift.create"}:
            chosen = "workplan" if wiz_scenario == "workplan.create" else "shift"

            next_memory = deep_merge(
                state_memory,
                {
                    "workstyle": {
                        "pending_confirmation": False,
                        "confirmation": {"confirmed": True},
                        "chosen_type": chosen,
                        "decision": {"workstyle_type": chosen},
                    }
                },
            )

            next_node = "workstyle.workplan_subagent" if chosen == "workplan" else "workstyle.shift_subagent"

            return {
                "state_memory": next_memory,
                "next_workstyle_node": next_node,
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
            # Marker for clients that draw the choice as a card (the web app); the text stays for the others.
            result = ResultEnvelope(
                ok=True,
                message="workstyle_choice_required",
                data={"proposed_type": proposed_type},
            ).model_dump()
            return {
                "result": result,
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

        # if decision.cancelled:
        #     next_memory = deep_merge(
        #         state_memory,
        #         {"workstyle": {"pending_confirmation": False, "confirmation": {"confirmed": False}, "chosen_type": None}},
        #     )
        #     return {
        #         "state_memory": next_memory,
        #         "response_text": "Okay — cancelled.",
        #         "next_workstyle_node": "__end__",
        #         "audit_log": events + [audit_event(node, "confirmation_cancelled", {})],
        #     }

        if decision.confirmed:
            final_type = decision.chosen_type or proposed_type
            if final_type not in ("workplan", "shift"):
                final_type = proposed_type

            next_memory = deep_merge(
                state_memory,
                {
                    "workstyle": {
                        "pending_confirmation": False,
                        "confirmation": {"confirmed": True},
                        "chosen_type": final_type,
                        "decision": {"workstyle_type": final_type},
                        "just_confirmed": True,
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
        nxt = state.get("next_workstyle_node") or "__end__"
        if nxt in (
            "workstyle.workplan_subagent",
            "workstyle.shift_subagent",
            "workstyle.standalone_add_office",
            "workstyle.standalone_add_team",
        ):
            return nxt
        return END

    g.add_node("workstyle.classify", classify_workstyle)
    g.add_node("workstyle.confirm_gate", confirm_gate_node)
    g.add_node("workstyle.workplan_subagent", workplan_subagent_node)
    g.add_node("workstyle.shift_subagent", shift_subagent_node)
    g.add_node("workstyle.standalone_add_office", standalone_add_office_node)
    g.add_node("workstyle.standalone_add_team", standalone_add_team_node)

    g.add_edge(START, "workstyle.classify")
    g.add_edge("workstyle.classify", "workstyle.confirm_gate")

    g.add_conditional_edges(
        "workstyle.confirm_gate",
        choose_workstyle_branch,
        {
            "workstyle.workplan_subagent": "workstyle.workplan_subagent",
            "workstyle.shift_subagent": "workstyle.shift_subagent",
            "workstyle.standalone_add_office": "workstyle.standalone_add_office",
            "workstyle.standalone_add_team": "workstyle.standalone_add_team",
            END: END,
        },
    )

    g.add_edge("workstyle.workplan_subagent", END)
    g.add_edge("workstyle.shift_subagent", END)
    g.add_edge("workstyle.standalone_add_office", END)
    g.add_edge("workstyle.standalone_add_team", END)

    return g.compile()
