import json
import hashlib
import logging
from typing import Any, Optional, Type

from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)


class LLMResult(BaseModel):
    raw_text: str
    raw_text_sha256: str
    parsed: Optional[dict[str, Any]] = None
    parse_ok: bool = False
    error: Optional[str] = None


class LLMService:
    """OpenAI wrapper that attempts to return structured output."""

    def __init__(self, api_key: str | None, model: str, prefer_responses_parse: bool = True) -> None:
        self._api_key = api_key
        self._model = model
        self._prefer_responses_parse = prefer_responses_parse

        self._client = None
        if api_key:
            try:
                from openai import OpenAI  # type: ignore

                self._client = OpenAI(api_key=api_key)
            except Exception as e:  # pragma: no cover
                logger.exception("Failed initializing OpenAI client: %s", e)
                self._client = None

    @staticmethod
    def _sha256(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _safe_trim(text: str, max_chars: int = 2000) -> str:
        text = text.strip()
        if len(text) <= max_chars:
            return text
        return text[:max_chars] + "...(trimmed)"

    def _offline_fallback(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_model: Type[BaseModel],
    ) -> Optional[dict[str, Any]]:
        """Offline heuristic inference for a small set of models.

        This is intentionally conservative; it is only meant to preserve
        basic routing and workstyle decisions when OpenAI is not configured.
        """

        name = getattr(output_model, "__name__", "")
        text = (user_prompt or "").lower()

        if name == "Intent":
            pending = "pending workstyle session: true" in text
            keywords = [
                "workplan",
                "work plan",
                "shift",
                "schedule",
                "roster",
                "clock in",
                "clock out",
                "attendance",
            ]
            if pending or any(k in text for k in keywords):
                return {
                    "module": "workstyle",
                    "action": "create",
                    "sensitivity": "write",
                    "confidence": 0.8 if pending else 0.6,
                    "needs_clarification": False,
                }
            return {
                "module": "knowledge_assistant",
                "action": "query",
                "sensitivity": "read_only",
                "confidence": 0.5,
                "needs_clarification": False,
            }

        if name == "WorkstyleDecision":
            shift_kw = ["shift", "overnight", "midnight", "night", "rotation", "cross"]
            if any(k in text for k in shift_kw):
                return {
                    "workstyle_type": "shift",
                    "confidence": 0.7,
                    "needs_clarification": False,
                    "rationale": "Offline heuristic matched shift-related keywords.",
                }
            return {
                "workstyle_type": "workplan",
                "confidence": 0.7,
                "needs_clarification": False,
                "rationale": "Offline heuristic defaulted to workplan.",
            }

        return None

    def infer_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_model: Type[BaseModel],
    ) -> tuple[LLMResult, Optional[BaseModel]]:
        """Attempt to produce structured output.

        Preferred path: Responses API structured parsing.
        Fallback: Chat Completions JSON mode + Pydantic validation.
        Offline: minimal heuristics for routing decisions.
        """

        if not self._client:
            offline = self._offline_fallback(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                output_model=output_model,
            )
            if offline is not None:
                raw = json.dumps(offline, ensure_ascii=False)
                res = LLMResult(
                    raw_text=raw,
                    raw_text_sha256=self._sha256(raw),
                    parsed=offline,
                    parse_ok=True,
                )
                return res, output_model.model_validate(offline)

            raw = "{}"
            res = LLMResult(
                raw_text=raw,
                raw_text_sha256=self._sha256(raw),
                parsed=None,
                parse_ok=False,
                error="OpenAI not configured; no offline heuristic for output_model",
            )
            return res, None

        # 1) Preferred path: OpenAI SDK structured parsing (Responses API)
        if self._prefer_responses_parse and hasattr(self._client.responses, "parse"):
            try:
                response = self._client.responses.parse(  # type: ignore[attr-defined]
                    model=self._model,
                    input=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    text_format=output_model,
                )

                parsed_obj = getattr(response, "output_parsed", None)
                raw_text = ""
                try:
                    raw_text = json.dumps(parsed_obj.model_dump(), ensure_ascii=False)
                except Exception:
                    raw_text = str(parsed_obj)

                raw_text = self._safe_trim(raw_text)
                res = LLMResult(
                    raw_text=raw_text,
                    raw_text_sha256=self._sha256(raw_text),
                    parsed=parsed_obj.model_dump() if parsed_obj else None,
                    parse_ok=parsed_obj is not None,
                )
                return res, parsed_obj
            except Exception as e:
                logger.warning("responses.parse failed; falling back to JSON mode: %s", e)

        # 2) Fallback path: Chat Completions JSON mode + Pydantic validation
        system_prompt_json = system_prompt + "\nReturn only valid JSON."

        try:
            completion = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": system_prompt_json},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_object"},
            )
            raw_text = completion.choices[0].message.content or "{}"
            raw_text = self._safe_trim(raw_text)
            parsed = json.loads(raw_text)

            obj = output_model.model_validate(parsed)
            res = LLMResult(
                raw_text=raw_text,
                raw_text_sha256=self._sha256(raw_text),
                parsed=parsed,
                parse_ok=True,
            )
            return res, obj
        except (ValidationError, json.JSONDecodeError) as e:
            raw_text = locals().get("raw_text", "") or ""
            raw_text = self._safe_trim(raw_text)
            res = LLMResult(
                raw_text=raw_text,
                raw_text_sha256=self._sha256(raw_text),
                parsed=None,
                parse_ok=False,
                error=f"{type(e).__name__}: {e}",
            )
            return res, None
        except Exception as e:
            raw_text = locals().get("raw_text", "") or ""
            raw_text = self._safe_trim(raw_text)
            res = LLMResult(
                raw_text=raw_text,
                raw_text_sha256=self._sha256(raw_text),
                parsed=None,
                parse_ok=False,
                error=f"{type(e).__name__}: {e}",
            )
            return res, None
