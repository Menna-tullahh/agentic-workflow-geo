from pydantic import BaseModel, Field, ConfigDict
from typing import Optional, Literal

WorkstyleType = Literal["workplan", "shift"]

class WorkstyleConfirmationDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # True => proceed to chosen_type (or proposed_type if chosen_type is None)
    confirmed: bool = False

    # True => user does NOT want to continue (cancel / no)
    cancelled: bool = False

    # Optional override: user explicitly indicated workplan or shift
    chosen_type: Optional[WorkstyleType] = None

    # If the message is not a confirmation response (e.g., user asks a help question),
    # the gate should not consume it; it should request routing to KA upstream.
    is_help_question: bool = False

    # If the user’s message is ambiguous
    needs_clarification: bool = False

    # Optional natural language short note for debugging/logging (not shown to user)
    rationale: Optional[str] = None
