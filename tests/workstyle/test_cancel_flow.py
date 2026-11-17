"""Cancelling a setup: the workstyle graph must stop at the cancel answer, not run the wizard over it."""
from app.modules.workstyle.graph import build_graph

ACTIVE_WIZARD = {"wizard": {"scenario": "workplan.create", "step": 8, "status": "awaiting_confirmation", "draft": {}}}


def run(user_text: str, memory: dict) -> dict:
    # llm=None: none of these paths may reach an LLM call.
    return build_graph(None).invoke({"command": {"payload": {"user_text": user_text}}, "state_memory": memory})


def test_cancel_asks_first_and_keeps_the_setup():
    out = run("cancel", ACTIVE_WIZARD)
    assert out["result"]["message"] == "workstyle_cancel_pending"
    assert out["state_memory"]["cancel_pending"] is True
    assert out["state_memory"]["wizard"]["status"] == "awaiting_confirmation"


def test_cancel_again_while_asked_asks_again():
    out = run("cancel", {**ACTIVE_WIZARD, "cancel_pending": True})
    assert out["result"]["message"] == "workstyle_cancel_pending"


def test_yes_cancels_and_clears_the_setup():
    out = run("yes", {**ACTIVE_WIZARD, "cancel_pending": True})
    assert out["result"]["message"] == "workstyle_cancelled"
    assert "wizard" not in out["state_memory"] and "cancel_pending" not in out["state_memory"]
