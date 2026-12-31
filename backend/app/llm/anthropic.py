"""Anthropic Claude provider (Messages REST API)."""

from __future__ import annotations

from typing import Optional

import httpx

from .base import ImageInput, LLMError, normalize_images, provider_http_error


class AnthropicProvider:
    name = "anthropic"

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
        content: list[dict] = []
        for item in normalize_images(image, images):
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": item.mime_type,
                        "data": item.base64_data,
                    },
                }
            )
        content.append({"type": "text", "text": user})
        payload = {
            "model": self.model,
            "max_tokens": 4096,
            "temperature": 0.2,
            "system": system,
            "messages": [{"role": "user", "content": content}],
        }
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
        }
        url = f"{self._base_url}/v1/messages"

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
            blocks = response.json()["content"]
            text = "".join(
                block.get("text", "")
                for block in blocks
                if block.get("type") == "text"
            )
        except (ValueError, KeyError, TypeError):
            raise LLMError("The AI provider sent an answer the app could not read.")
        if not text:
            raise LLMError("The AI provider sent an empty answer. Please try again.")
        return text
