"""Google Gemini provider (generateContent REST API)."""

from __future__ import annotations

from typing import Optional
from urllib.parse import quote

import httpx

from .base import ImageInput, LLMError, normalize_images, provider_http_error


class GeminiProvider:
    name = "gemini"

    def __init__(self, *, model: str, api_key: str, base_url: str, timeout: float):
        self.model = model
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    async def complete(
        self, system: str, user: str,
        image: Optional[ImageInput] = None,
        images: Optional[list[ImageInput]] = None,
    ) -> str:
        parts: list[dict] = [{"text": user}]
        for item in normalize_images(image, images):
            parts.append(
                {
                    "inline_data": {
                        "mime_type": item.mime_type,
                        "data": item.base64_data,
                    }
                }
            )
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
        url = (
            f"{self._base_url}/v1beta/models/"
            f"{quote(self.model, safe='')}:generateContent"
        )
        headers = {"x-goog-api-key": self._api_key}

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError:
            raise LLMError(
                "The app could not reach the AI provider. "
                "Please check the internet and LLM_BASE_URL, then try again.",
                status_code=503,
            )

        if response.status_code != 200:
            raise provider_http_error(response.status_code)

        try:
            parts_out = response.json()["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts_out)
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("The AI provider sent an answer the app could not read.")
        if not text:
            raise LLMError("The AI provider sent an empty answer. Please try again.")
        return text
