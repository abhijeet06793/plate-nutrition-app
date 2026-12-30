"""OpenAI-compatible chat completions provider.

Works with OpenAI, OpenRouter, Groq, Together, and local servers that
speak the same API (vLLM, Ollama's OpenAI-compatible endpoint, ...).
Only LLM_BASE_URL, LLM_MODEL and LLM_API_KEY change between them.
"""

from __future__ import annotations

from typing import Optional

import httpx

from .base import ImageInput, LLMError, provider_http_error


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def __init__(self, *, model: str, api_key: str, base_url: str, timeout: float):
        self.model = model
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    async def complete(
        self, system: str, user: str, image: Optional[ImageInput] = None
    ) -> str:
        content: list[dict] = [{"type": "text", "text": user}]
        if image is not None:
            content.append(
                {"type": "image_url", "image_url": {"url": image.data_url}}
            )
        payload = {
            "model": self.model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        headers = {"Authorization": f"Bearer {self._api_key}"}
        url = f"{self._base_url}/chat/completions"

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
                if response.status_code == 400 and "response_format" in payload:
                    # Some compatible servers do not support response_format.
                    # Retry once without it; the prompt still demands JSON.
                    payload.pop("response_format")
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
            text = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("The AI provider sent an answer the app could not read.")
        if not text:
            raise LLMError("The AI provider sent an empty answer. Please try again.")
        return text
