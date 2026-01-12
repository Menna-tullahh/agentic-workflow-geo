from __future__ import annotations

from typing import Any, Dict, Optional

from langgraph.graph import StateGraph, START, END

from app.llm.service import LLMService
from app.modules.workstyle.contracts import WorkstyleRouteDecision, WorkstyleKind
from app.orchestrator.state import OrchestratorState, audit_event, state_get
from app.orchestrator.contracts import ResultEnvelope
from app.modules.workstyle.subagents.workplan import workplan_subagent_node
from app.modules.workstyle.subagents.shift import shift_subagent_node


_YES = {"yes", "y", "yeah", "yep", "ok", "okay", "sure", "confirm", "confirmed", "proceed", "go ahead", "continue"}
_NO = {"no", "n", "nope", "cancel", "stop", "don't", "do not"}
_CANCEL = {"cancel", "abort", "stop", "exit", "quit"}


WORKSTYLE_KIND_ROUTER_SYSTEM_PROMPT = """
You are GeoInTime Workstyle Router.

Your job: decide whether the user intends a WORKPLAN or a SHIFT.

Definitions:
- WORKPLAN: fixed working hours "from–to" that do NOT cross midnight. No midnight workplan.
- SHIFT: flexible working hours and a shift may be at midnight / overnight / rotating.

Output must be valid JSON and match this schema exactly:
{
  "kind": "workplan" | "shift" | "unknown",
  "confidence": 0..1,
  "rationale": "short reason (<=280 chars)",
  "needs_user_choice": boolean,
  "signals": { ... optional diagnostics ... }
}

Rules:
- If user says "workplan" -> kind=workplan (high confidence).
- If user says "shift" or mentions "midnight/overnight/night/rotation" -> kind=shift.
- If the schedule crosses midnight (e.g., 10pm-6am) -> kind=shift.
- If unclear/ambiguous or user is asking general questions -> kind=unknown and needs_user_choice=true.
Return ONLY JSON.
""".strip()


def _get_state_memory(state: OrchestratorState) -> Dict[str, Any]:
    mem = state_get(state, "state_memory")
    return mem if isinstance(mem, dict) else {}


def _set_state_memory(state: OrchestratorState, updates: Dict[str, Any]) -> Dict[str, Any]:
    mem = dict(_get_state_memory(state))
    for k, v in updates.items():
        mem[k] = v
    return mem


def _norm(text: str) -> str:
    return (text or "").strip().lower()


def _is_cancel(text: str) -> bool:
    return _norm(text) in _CANCEL


def _parse_yes_no(text: str) -> Optional[bool]:
    t = _norm(text)
    if t in _YES:
        return True
    if t in _NO:
        return False
    return None


def _explicit_kind(text: str) -> Optional[WorkstyleKind]:
    t = _norm(text)
    if "shift" in t:
        return "shift"
    if "workplan" in t or "work plan" in t:
        return "workplan"
    return None


def _kind_label(kind: WorkstyleKind) -> str:
    if kind == "workplan":
        return "Workplan"
    if kind == "shift":
        return "Shift"
    return "Workplan or Shift"


def _explanation() -> str:
    return (
        "Reminder: a Workplan is fixed hours (from–to) and cannot be a midnight schedule. "
        "A Shift is flexible working hours and can be at midnight."
    )


def _llm_decide_kind(llm: LLMService, user_text: str) -> tuple[WorkstyleKind, float, Dict[str, Any], Optional[str], bool]:
    """
    Returns:
      kind, confidence, signals, rationale, needs_user_choice
    Safe fallback: unknown if parse fails or LLM not configured.
    """
    llm_res, parsed = llm.infer_structured(
        system_prompt=WORKSTYLE_KIND_ROUTER_SYSTEM_PROMPT,
        user_prompt=f"User request: {user_text}",
        output_model=WorkstyleRouteDecision,
    )

    audit_signals: Dict[str, Any] = {
        "parse_ok": llm_res.parse_ok,
        "error": llm_res.error,
        "raw_text_sha256": llm_res.raw_text_sha256,
        "raw_text_preview": llm_res.raw_text[:400],
    }

    if parsed is None:
        return "unknown", 0.0, audit_signals, None, True

    signals = dict(audit_signals)
    # Merge any model-provided signals, but keep ours
    try:
        signals.update(parsed.signals or {})
    except Exception:
        pass

    return parsed.kind, float(parsed.confidence), signals, parsed.rationale, bool(parsed.needs_user_choice)


def build_graph(*, llm: LLMService):
    """
    Workstyle subgraph:
      - LLM decides workplan vs shift
      - Ask user to confirm
      - Route to the confirmed subagent
    """

    g = StateGraph(OrchestratorState)

    def route_node(state: OrchestratorState) -> Dict[str, Any]:
        node = "workstyle.route"

        text = state_get(state, "normalized_message") or ""
        mem = _get_state_memory(state)
        wmem = mem.get("workstyle") or {}
        pending = bool(wmem.get("pending_confirmation"))

        if _is_cancel(text):
            new_mem = _set_state_memory(state, {
                "workstyle": {"pending_confirmation": False, "proposed_kind": "unknown", "_next": "end"},
                "wizard": {"status": "idle", "scenario": None},
                "_clear_session": True,

            })
            result = ResultEnvelope(ok=True, message="workstyle_cancelled", data={}).model_dump()
            return {
                "state_memory": new_mem,
                "result": result,
                "response_text": "Cancelled the current workstyle flow. Tell me what you would like to do next.",
                "workstyle_next": "end",
                "audit_log": [audit_event(node, "cancelled", {"result": result})],
            }

        if pending:
            new_mem = _set_state_memory(state, {
                "workstyle": {**dict(wmem), "_next": "handle_confirmation"}
            })
            return {
                "state_memory": new_mem,
                "audit_log": [audit_event(node, "pending_confirmation_detected", {"pending": True})],
            }
        
        new_mem = _set_state_memory(state, {
            "workstyle": {**dict(wmem), "_next": "propose_kind"}
        })

        return {
            "state_memory": new_mem,
            "audit_log": [audit_event(node, "routing_to_propose_kind", {})],
        }

    def propose_kind_node(state: OrchestratorState) -> Dict[str, Any]:
        node = "workstyle.propose_kind"
        text = state_get(state, "normalized_message") or ""

        kind, confidence, signals, rationale, needs_user_choice = _llm_decide_kind(llm, text)

        # Persist pending confirmation so the top-level router won't bounce on "yes"/"no".
        new_mem = _set_state_memory(state, {
            "workstyle": {
                "pending_confirmation": True,
                "proposed_kind": kind,
                "confidence": confidence,
                "signals": signals,
                "rationale": rationale,
            },
            "wizard": {
                "status": "awaiting_confirmation",
                "scenario": "workstyle.triage",
            },
        })

        decision = _kind_label(kind)
        explanation = _explanation()
        if kind in {"workplan", "shift"} and not needs_user_choice:
            response = (
                f"Based on your request, I believe you want to create a {decision}. "
                f"{explanation} "
                f"Please confirm: should I continue with {decision}? (yes/no)"
            )
        else:
            response = (
                f"I could not confidently decide whether you want a Workplan or a Shift. "
                f"{explanation} "
                "Which one do you want to create? Reply with 'workplan' or 'shift'."
            )

        result = ResultEnvelope(
            ok=True,
            message="workstyle_kind_proposed",
            data={
                "proposed_kind": kind,
                "confidence": confidence,
                "rationale": rationale,
                "signals": signals,
            },
        ).model_dump()

        return {
            "state_memory": new_mem,
            "result": result,
            "response_text": response,
            "workstyle_next": "end",
            "audit_log": [audit_event(node, "proposed_kind_llm", {"result": result})],
        }

    def handle_confirmation_node(state: OrchestratorState) -> Dict[str, Any]:
        node = "workstyle.handle_confirmation"
        text = state_get(state, "normalized_message") or ""

        mem = _get_state_memory(state)
        wmem = mem.get("workstyle") or {}
        proposed: WorkstyleKind = str(wmem.get("proposed_kind") or "unknown")  # type: ignore[assignment]

        explicit = _explicit_kind(text)
        if explicit is not None and explicit in {"workplan", "shift"}:
            proposed = explicit

        yn = _parse_yes_no(text)

        # If user explicitly selected kind (workplan/shift) without yes/no, ask confirmation.
        if explicit is not None and yn is None:
            new_mem = _set_state_memory(state, {
                "workstyle": {**dict(wmem), "pending_confirmation": True, "proposed_kind": proposed},
                "wizard": {"status": "awaiting_confirmation", "scenario": "workstyle.triage"},
            })
            decision = _kind_label(proposed)
            response = (
                f"Understood. You selected {decision}. "
                f"{_explanation()} "
                f"Please confirm: should I continue with {decision}? (yes/no)"
            )
            result = ResultEnvelope(ok=True, message="workstyle_kind_selected", data={"selected_kind": proposed}).model_dump()
            return {
                "state_memory": new_mem,
                "result": result,
                "response_text": response,
                "workstyle_next": "end",
                "audit_log": [audit_event(node, "explicit_kind_selected", {"result": result})],
            }

        if yn is True:
            if proposed not in {"workplan", "shift"}:
                # Still unknown; require explicit selection
                new_mem = _set_state_memory(state, {
                    "workstyle": {**dict(wmem), "pending_confirmation": True, "proposed_kind": "unknown"},
                    "wizard": {"status": "awaiting_confirmation", "scenario": "workstyle.triage"},
                })
                result = ResultEnvelope(ok=True, message="workstyle_confirmation_missing_kind", data={}).model_dump()
                return {
                    "state_memory": new_mem,
                    "result": result,
                    "response_text": "Please specify which one you want: 'workplan' or 'shift'.",
                    "workstyle_next": "end",
                    "audit_log": [audit_event(node, "confirm_yes_but_kind_unknown", {"result": result}, severity="warning")],
                }

            # Confirmed: clear pending flag and route to subagent.
            scenario = f"workstyle.{proposed}"
            new_mem = _set_state_memory(state, {
                "workstyle": {**dict(wmem), "pending_confirmation": False, "confirmed_kind": proposed},
                "wizard": {"status": "in_progress", "scenario": scenario},
            })
            result = ResultEnvelope(ok=True, message="workstyle_routing_confirmed", data={"confirmed_kind": proposed}).model_dump()
            
            new_mem = _set_state_memory(state, {
                    "workstyle": {**dict(wmem), "_next": "route_to_workplan", "pending_confirmation": False, "confirmed_kind": proposed},
                    "wizard": {"status": "in_progress", "scenario": f"workstyle.{proposed}"},
                })
            return {
                "state_memory": new_mem,
                "result": result,
                # "workstyle_next": "route_to_workplan" if proposed == "workplan" else "route_to_shift",
                "audit_log": [audit_event(node, "confirmed", {"result": result})],
            }

        if yn is False:
            # User rejected; force explicit selection.
            new_mem = _set_state_memory(state, {
                "workstyle": {**dict(wmem), "pending_confirmation": True, "proposed_kind": "unknown"},
                "wizard": {"status": "awaiting_confirmation", "scenario": "workstyle.triage"},
            })
            result = ResultEnvelope(ok=True, message="workstyle_routing_rejected", data={}).model_dump()
 
            return {
                "state_memory": new_mem,
                "result": result,
                "response_text": (
                    "No problem. Which one do you want to create? Reply with 'workplan' or 'shift'. "
                    f"{_explanation()}"
                ),
                "workstyle_next": "end",
                "audit_log": [audit_event(node, "rejected", {"result": result})],
            }

        # Not yes/no and not explicit selection: use LLM again to re-propose (do NOT auto-route).
        inferred, confidence, signals, rationale, needs_user_choice = _llm_decide_kind(llm, text)

        if inferred in {"workplan", "shift"} and not needs_user_choice:
            new_mem = _set_state_memory(state, {
                "workstyle": {
                    **dict(wmem),
                    "pending_confirmation": True,
                    "proposed_kind": inferred,
                    "confidence": confidence,
                    "signals": signals,
                    "rationale": rationale,
                },
                "wizard": {"status": "awaiting_confirmation", "scenario": "workstyle.triage"},
            })
            decision = _kind_label(inferred)
            result = ResultEnvelope(
                ok=True,
                message="workstyle_kind_reproposed",
                data={"proposed_kind": inferred, "confidence": confidence, "rationale": rationale, "signals": signals},
            ).model_dump()
            return {
                "state_memory": new_mem,
                "result": result,
                "response_text": (
                    f"I interpret your last message as {decision}. "
                    f"{_explanation()} "
                    f"Please confirm: should I continue with {decision}? (yes/no)"
                ),
                "workstyle_next": "end",
                "audit_log": [audit_event(node, "reproposed_llm", {"result": result})],
            }

        # Still ambiguous: ask explicit pick
        new_mem = _set_state_memory(state, {
            "workstyle": {**dict(wmem), "pending_confirmation": True, "proposed_kind": "unknown"},
            "wizard": {"status": "awaiting_confirmation", "scenario": "workstyle.triage"},
        })
        result = ResultEnvelope(ok=True, message="workstyle_confirmation_unrecognized", data={}).model_dump()
        return {
            "state_memory": new_mem,
            "result": result,
            "response_text": "Please reply with 'yes' or 'no', or explicitly choose 'workplan' or 'shift'.",
            "workstyle_next": "end",
            "audit_log": [audit_event(node, "unrecognized_confirmation", {"result": result}, severity="warning")],
        }

    g.add_node("workstyle_route", route_node)
    g.add_node("workstyle_propose_kind", propose_kind_node)
    g.add_node("workstyle_handle_confirmation", handle_confirmation_node)
    g.add_node("workstyle_workplan", workplan_subagent_node)
    g.add_node("workstyle_shift", shift_subagent_node)

    g.add_edge(START, "workstyle_route")

    def choose_next(state: OrchestratorState) -> str:
        mem = _get_state_memory(state)
        wmem = mem.get("workstyle") or {}
        nxt = wmem.get("_next")

        if nxt == "handle_confirmation":
            return "workstyle_handle_confirmation"
        if nxt == "propose_kind":
            return "workstyle_propose_kind"
        if nxt == "route_to_workplan":
            return "workstyle_workplan"
        if nxt == "route_to_shift":
            return "workstyle_shift"
        return END
    
    g.add_conditional_edges(
        "workstyle_route",
        choose_next,
        {
            "workstyle_handle_confirmation": "workstyle_handle_confirmation",
            "workstyle_propose_kind": "workstyle_propose_kind",
            "workstyle_workplan": "workstyle_workplan",
            "workstyle_shift": "workstyle_shift",
            END: END,
        },
    )

    g.add_edge("workstyle_propose_kind", END)

    def choose_after_confirm(state: OrchestratorState) -> str:
        mem = _get_state_memory(state)
        wmem = mem.get("workstyle") or {}
        nxt = wmem.get("_next")

        if nxt == "route_to_workplan":
            return "workstyle_workplan"
        if nxt == "route_to_shift":
            return "workstyle_shift"
        return END

    g.add_conditional_edges(
        "workstyle_handle_confirmation",
        choose_after_confirm,
        {
            "workstyle_workplan": "workstyle_workplan",
            "workstyle_shift": "workstyle_shift",
            END: END,
        },
    )

    g.add_edge("workstyle_workplan", END)
    g.add_edge("workstyle_shift", END)

    return g.compile()
