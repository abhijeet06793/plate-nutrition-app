"""Speech-to-text through Groq Whisper.

The phone records the user's voice and sends the audio here. We pass
it to Groq's transcription endpoint (same API key and base URL as the
vision model) and return plain text. The frontend puts that text in
the typing box, so the user can check and edit it before the normal
LLM flow runs. No transcript is ever invented: on any failure we
raise a clear error.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from .config import Settings
from .llm.base import LLMError, LLMNotConfigured

logger = logging.getLogger(__name__)

# Spelling hints so food words in English, Hindi and Hinglish come
# out right. Language is NOT forced: Whisper auto-detects, which
# handles Hindi/Hinglish speech better than forcing English.
FOOD_PROMPT = (
    "Food names in English, Hindi and Hinglish: roti, dal, sabzi, "
    "paneer, khichdi, chawal, aloo, gobi, matar, dahi, doodh, anda, "
    "murgi, machli, salad, soup, sandwich, pasta, pizza, burger, "
    "ek katori, do roti, aadha plate, bina cheeni."
)

TRANSIENT_STATUSES = {429, 500, 502, 503, 504}


def is_groq(settings: Settings) -> bool:
    return (
        settings.llm_provider.strip().lower() == "groq"
        or "api.groq.com" in settings.base_url
    )


async def transcribe_audio(
    settings: Settings,
    data: bytes,
    filename: str,
    content_type: str,
    _transport: Optional[httpx.AsyncBaseTransport] = None,
) -> str:
    """Send audio to Groq Whisper and return the transcript text."""
    if not settings.llm_api_key.strip():
        raise LLMNotConfigured(
            "Speech is not set up yet. Please type instead, or add "
            "the Groq API key in the server settings."
        )
    if not is_groq(settings):
        raise LLMNotConfigured(
            "Speech works only with the Groq provider. Please type "
            "instead, or set LLM_BASE_URL to Groq in the server settings."
        )

    url = f"{settings.base_url}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {settings.llm_api_key.strip()}"}
    form = {
        "model": settings.stt_model.strip() or "whisper-large-v3-turbo",
        "response_format": "json",
        "temperature": "0",
        "prompt": FOOD_PROMPT,
    }

    last_error: Optional[LLMError] = None
    for attempt in (1, 2):
        try:
            async with httpx.AsyncClient(
                timeout=60.0, transport=_transport
            ) as client:
                response = await client.post(
                    url,
                    headers=headers,
                    data=form,
                    files={"file": (filename, data, content_type)},
                )
        except httpx.HTTPError:
            logger.warning("stt attempt=%s network error", attempt)
            last_error = LLMError(
                "Speech service could not be reached. "
                "Please try again, or type instead.",
                status_code=503,
            )
            if attempt == 1:
                await asyncio.sleep(2)
                continue
            raise last_error

        logger.info("stt attempt=%s status=%s", attempt, response.status_code)
        if response.status_code == 200:
            try:
                text = str(response.json().get("text", "")).strip()
            except ValueError:
                text = ""
            if not text:
                raise LLMError(
                    "We could not hear any words. Please speak a "
                    "little louder and try again, or type instead.",
                    status_code=422,
                )
            return text

        if response.status_code in (401, 403):
            raise LLMError(
                "The speech provider did not accept the API key. "
                "Please check the key in the server settings."
            )
        if response.status_code == 404:
            raise LLMError(
                "The speech model was not found. "
                "Please check STT_MODEL in the server settings."
            )
        if response.status_code in TRANSIENT_STATUSES:
            last_error = LLMError(
                "The speech service is busy right now. "
                "Please wait a little and try again, or type instead.",
                status_code=503,
            )
            if attempt == 1:
                await asyncio.sleep(2)
                continue
            raise last_error
        raise LLMError(
            "Speech could not be understood. "
            "Please try again, or type instead.",
            status_code=422,
        )
    raise last_error or LLMError("Speech failed. Please type instead.")
