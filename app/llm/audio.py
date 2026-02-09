import io
import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class TranscriptionResult:
    text: str
    language: Optional[str] = None


class AudioTranscriptionService:
    """OpenAI Speech-to-Text wrapper (server-side).

    Notes:
    - We avoid any request-body models here; the API accepts only an audio file.
    - We prefer `verbose_json` to capture detected language when available.
    """

    def __init__(self, api_key: str | None, model: str) -> None:
        self._model = model
        self._client = None

        if not api_key:
            return

        try:
            from openai import OpenAI  # type: ignore

            self._client = OpenAI(api_key=api_key)
        except Exception as e:  # pragma: no cover
            logger.exception("Failed to initialize OpenAI client for audio: %s", e)
            self._client = None

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        language: Optional[str] = None,
    ) -> TranscriptionResult:
        if not self._client:
            raise RuntimeError("Speech-to-text not configured (OPENAI_API_KEY missing)")

        bio = io.BytesIO(audio_bytes)
        bio.name = filename

        # Prefer verbose_json to get language field.
        try:
            resp = self._client.audio.transcriptions.create(
                model=self._model,
                file=bio,
                language=language,
                response_format="verbose_json",
            )
            text = getattr(resp, "text", None) or ""
            lang = getattr(resp, "language", None)
            return TranscriptionResult(text=text.strip(), language=lang)
        except Exception as e:
            logger.warning("STT verbose_json failed; retrying as text. err=%s", e)
            bio.seek(0)
            resp = self._client.audio.transcriptions.create(
                model=self._model,
                file=bio,
                language=language,
                response_format="text",
            )
            if isinstance(resp, str):
                return TranscriptionResult(text=resp.strip(), language=None)
            return TranscriptionResult(text=(getattr(resp, "text", "") or str(resp)).strip(), language=None)
