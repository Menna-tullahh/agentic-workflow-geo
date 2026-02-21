from __future__ import annotations

from typing import Optional
from pydantic import BaseModel

from app.llm.service import LLMService
from app.modules.workstyle.subagents.shift.contracts import SkipDecision
from app.modules.workstyle.subagents.shift.general_prompt import SKIP_INTENT_PROMPT


def _llm_extract(
    llm: LLMService,
    *,
    system_prompt: str,
    user_text: str,
    model: type[BaseModel],
) -> Optional[BaseModel]:
    _, obj = llm.infer_structured(
        system_prompt=system_prompt,
        user_prompt=f"User text: {user_text}",
        output_model=model,
    )
    return obj


def is_skip_intent(llm: LLMService, text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False

    quick = {
        "skip", "skip it", "skip this", "use default", "use defaults", "default",
        "keep default", "leave default", "not needed", "no need", "ignore", "leave it",
        "continue", "next"
    }
    if t in quick:
        return True

    obj = _llm_extract(
        llm,
        system_prompt=SKIP_INTENT_PROMPT,
        user_text=text,
        model=SkipDecision,
    )
    if isinstance(obj, SkipDecision):
        return bool(obj.skip)
    return False
