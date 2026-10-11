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
    """
    Single OpenAI wrapper.

    Design goals:
    - No free-form strings driving control flow: always parse/validate into a Pydantic model.
    - Return raw output (trimmed/hashed) for auditing.
    - Degrade gracefully when OpenAI is not configured.
    """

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

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    @property
    def model(self) -> str:
        """The model name this wrapper calls (for debug output)."""
        return self._model

    @staticmethod
    def _sha256(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _safe_trim(text: str, max_chars: int = 2000) -> str:
        text = text.strip()
        if len(text) <= max_chars:
            return text
        return text[:max_chars] + "...(trimmed)"

    def infer_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_model: Type[BaseModel],
    ) -> tuple[LLMResult, Optional[BaseModel]]:
        """
        Attempt to produce structured output. Prefer `client.responses.parse` if available,
        else use JSON mode and validate via Pydantic.
        """
        if not self._client:
            # No OpenAI configured: deterministic "no-LLM" response
            raw = '{"module":"knowledge_assistant","action":"query","sensitivity":"read_only","confidence":0.0,"needs_clarification":true}'
            res = LLMResult(
                raw_text=raw,
                raw_text_sha256=self._sha256(raw),
                parsed=json.loads(raw),
                parse_ok=True,
            )
            return res, output_model.model_validate(res.parsed)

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
                # raw text can vary by SDK; keep best-effort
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
        # JSON mode requires the word "JSON" somewhere in context (per OpenAI docs).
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
