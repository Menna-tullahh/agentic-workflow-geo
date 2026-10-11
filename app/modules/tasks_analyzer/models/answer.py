"""The final answer: what the answering LLM must return, and what the composer hands back."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class AnswerOutput(BaseModel):           # LLM-facing, strict (no defaults)
    model_config = ConfigDict(extra="forbid")
    response_text: str
    follow_ups: list[str]


@dataclass(frozen=True)
class AnswerResult:
    text: str
    follow_ups: list[str]                # ≤ 3, each ≤ 80 chars, same language
    source: Literal["llm", "template"]
    grounding: Literal["pass", "retry_pass", "fallback", "skipped"]
    llm_calls: int
    bad_numbers: list[str]               # last grounding failure (audit)
    issues: list[str] = field(default_factory=list)       # last refusal: missing_figures, yes_no_mismatch, empty_answer
    trace: dict[str, Any] = field(default_factory=dict)   # debug view: payload, prompts, every LLM attempt
