"""A scripted stand-in for LLMService: no network, no API key."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from pydantic import BaseModel

from app.llm.service import LLMResult


class FakeLLM:
    """Scripted stand-in for LLMService. `responses` items are consumed in order:
    a BaseModel / dict (validated into output_model) / None (parse failure) /
    a callable(system_prompt, user_prompt, output_model) -> BaseModel | None.
    Asking for more responses than were scripted raises AssertionError (a test bug, not a silent pass)."""

    is_configured: bool = True
    model: str = "fake-llm"
    calls: list[dict]                      # {"system_prompt", "user_prompt", "output_model"}

    def __init__(self, responses: list, *, configured: bool = True) -> None:
        self._responses = list(responses)
        self.is_configured = configured
        self.calls = []

    def infer_structured(
        self, *, system_prompt: str, user_prompt: str, output_model: type[BaseModel]
    ) -> tuple[LLMResult, BaseModel | None]:
        self.calls.append({"system_prompt": system_prompt, "user_prompt": user_prompt, "output_model": output_model})
        if not self._responses:
            raise AssertionError(f"FakeLLM: call #{len(self.calls)} but no scripted response is left")
        item: Any = self._responses.pop(0)
        if callable(item) and not isinstance(item, (BaseModel, dict)):
            item = item(system_prompt, user_prompt, output_model)
        if item is None:
            return self._result("", None, "parse_failed"), None
        obj = item if isinstance(item, BaseModel) else output_model.model_validate(item)
        raw = obj.model_dump_json()
        return self._result(raw, json.loads(raw), None), obj

    @staticmethod
    def _result(raw: str, parsed: dict | None, error: str | None) -> LLMResult:
        return LLMResult(
            raw_text=raw,
            raw_text_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            parsed=parsed,
            parse_ok=parsed is not None,
            error=error,
        )
