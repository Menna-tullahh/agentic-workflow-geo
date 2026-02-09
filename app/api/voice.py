from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from app.api.schemas import TranscribeResponse
from app.core.language import is_arabic_locale
from app.llm.audio import AudioTranscriptionService
from app.security.jwt_auth import require_jwt, require_jwt_for_orchestrate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/voice", tags=["voice"])

MAX_AUDIO_BYTES = 12 * 1024 * 1024  # 12MB


@router.post("/transcribe", response_model=TranscribeResponse)
async def transcribe(
    request: Request,
    audio: UploadFile = File(...),
    locale: str = "en-US",  # query param
    _claims: dict = Depends(require_jwt),   # ✅ no req body required

    # _claims: dict = Depends(require_jwt_for_orchestrate),
) -> TranscribeResponse:
    """Transcribe audio to text.

    IMPORTANT:
    - This endpoint accepts ONLY an audio file.
    - No JSON body, no `req`.
    """

    settings = request.app.state.settings

    if not audio.content_type or not audio.content_type.startswith("audio/"):
        raise HTTPException(status_code=400, detail="Invalid audio content type")

    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty audio upload")
    if len(raw) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Audio file too large")

    stt_model = getattr(settings, "openai_stt_model", "gpt-4o-mini-transcribe")
    svc = AudioTranscriptionService(api_key=settings.openai_api_key, model=stt_model)

    if not svc.is_configured:
        raise HTTPException(status_code=503, detail="Speech-to-text is not configured (OPENAI_API_KEY missing)")

    lang_hint: Optional[str] = "ar" if is_arabic_locale(locale) else None

    try:
        result = svc.transcribe(
            audio_bytes=raw,
            filename=audio.filename or "audio.webm",
            language=lang_hint,
        )
        if not result.text:
            raise HTTPException(status_code=422, detail="Could not transcribe audio")
        return TranscribeResponse(text=result.text, language=result.language)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Voice transcription failed: %s", e)
        raise HTTPException(status_code=500, detail="Voice transcription failed")
