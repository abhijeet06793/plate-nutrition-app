"""OpenAI-compatible chat completions provider.

Works with OpenAI, OpenRouter, Groq, Together, and local servers that
speak the same API (vLLM, Ollama's OpenAI-compatible endpoint, ...).
Only LLM_BASE_URL, LLM_MODEL and LLM_API_KEY change between them.

Resilience: free models are often busy (HTTP 503/429). Transient errors
are retried with short backoff, and when the model is the OpenRouter
free router (``openrouter/free``) we fall back to specific free vision
models, verified against https://openrouter.ai/api/v1/models.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import AsyncIterator, Awaitable, Callable, Optional

import httpx

from .base import ImageInput, LLMError, normalize_images, provider_http_error

logger = logging.getLogger(__name__)

# Verified 2026-12-31 on OpenRouter's public models list: each accepts
# image + text input and is free.
FREE_VISION_FALLBACKS = [
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "particle-ai/particle-1:free",
]

TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
BACKOFF_SECONDS = [2.0, 5.0]  # waits before retry 2 and 3 of the main model
MAX_ATTEMPT_TIMEOUT = 60.0  # keep total well inside the function timeout

ALL_BUSY_MESSAGE = (
    "The AI is busy right now. "
    "Please wait 1 minute and try again. Your photo was not saved."
)


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        base_url: str,
        timeout: float,
        _transport: Optional[httpx.AsyncBaseTransport] = None,
        _sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.model = model
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = min(timeout, MAX_ATTEMPT_TIMEOUT)
        self._transport = _transport
        self._sleep = _sleep

    def _models_to_try(self) -> list[str]:
        if self.model == "openrouter/free":
            return [self.model, *FREE_VISION_FALLBACKS]
        return [self.model]

    async def complete(
        self, system: str, user: str,
        image: Optional[ImageInput] = None,
        images: Optional[list[ImageInput]] = None,
    ) -> str:
        content: list[dict] = [{"type": "text", "text": user}]
        for item in normalize_images(image, images):
            content.append(
                {"type": "image_url", "image_url": {"url": item.data_url}}
            )
        headers = {"Authorization": f"Bearer {self._api_key}"}
        url = f"{self._base_url}/chat/completions"

        last_error: Optional[LLMError] = None
        async with httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport
        ) as client:
            for model_index, model in enumerate(self._models_to_try()):
                # Main model: up to 3 attempts. Fallbacks: 1 attempt each.
                attempts = 3 if model_index == 0 else 1
                for attempt in range(1, attempts + 1):
                    if attempt > 1:
                        await self._sleep(BACKOFF_SECONDS[attempt - 2])
                    payload = {
                        "model": model,
                        "temperature": 0.2,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": content},
                        ],
                    }
                    logger.info(
                        "LLM attempt model=%s attempt=%s", model, attempt
                    )
                    try:
                        response = await client.post(
                            url, json=payload, headers=headers
                        )
                        if response.status_code == 400:
                            # Some servers/models reject response_format.
                            payload.pop("response_format")
                            response = await client.post(
                                url, json=payload, headers=headers
                            )
                    except httpx.HTTPError:
                        logger.warning(
                            "LLM attempt failed model=%s attempt=%s error=network",
                            model, attempt,
                        )
                        last_error = LLMError(ALL_BUSY_MESSAGE, status_code=503)
                        continue

                    if response.status_code == 200:
                        return self._read_text(response)

                    logger.warning(
                        "LLM attempt failed model=%s attempt=%s status=%s",
                        model, attempt, response.status_code,
                    )
                    if response.status_code in TRANSIENT_STATUSES or (
                        response.status_code in (400, 404)
                        and len(self._models_to_try()) > 1
                    ):
                        last_error = LLMError(ALL_BUSY_MESSAGE, status_code=503)
                        continue
                    # Real config errors (bad key etc.): fail fast, clearly.
                    raise provider_http_error(response.status_code)

        raise last_error or LLMError(ALL_BUSY_MESSAGE, status_code=503)


    async def stream_complete(
        self, system: str, user: str,
        image: Optional[ImageInput] = None,
        images: Optional[list[ImageInput]] = None,
    ) -> AsyncIterator[str]:
        """Yield answer text pieces as the model writes them (SSE).

        Same retry/fallback idea as complete(), but a retry is only
        possible before the first piece arrives; after that we must not
        restart, or the user would see the answer twice.
        """
        content: list[dict] = [{"type": "text", "text": user}]
        for item in normalize_images(image, images):
            content.append(
                {"type": "image_url", "image_url": {"url": item.data_url}}
            )
        headers = {"Authorization": f"Bearer {self._api_key}"}
        url = f"{self._base_url}/chat/completions"
        last_error: Optional[LLMError] = None
        async with httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport
        ) as client:
            for model_index, model in enumerate(self._models_to_try()):
                attempts = 3 if model_index == 0 else 1
                for attempt in range(1, attempts + 1):
                    if attempt > 1:
                        await self._sleep(BACKOFF_SECONDS[attempt - 2])
                    payload = {
                        "model": model,
                        "temperature": 0.2,
                        "stream": True,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": content},
                        ],
                    }
                    yielded = False
                    try:
                        async with client.stream(
                            "POST", url, json=payload, headers=headers
                        ) as response:
                            if response.status_code != 200:
                                await response.aread()
                                logger.warning(
                                    "LLM stream failed model=%s attempt=%s status=%s",
                                    model, attempt, response.status_code,
                                )
                                if response.status_code in TRANSIENT_STATUSES or (
                                    response.status_code in (400, 404)
                                    and len(self._models_to_try()) > 1
                                ):
                                    last_error = LLMError(
                                        ALL_BUSY_MESSAGE, status_code=503
                                    )
                                    continue
                                raise provider_http_error(response.status_code)
                            async for line in response.aiter_lines():
                                if not line.startswith("data:"):
                                    continue
                                data = line[5:].strip()
                                if data == "[DONE]":
                                    break
                                try:
                                    delta = json.loads(data)["choices"][0]["delta"]
                                except (ValueError, KeyError, IndexError, TypeError):
                                    continue
                                piece = delta.get("content") or ""
                                if piece:
                                    yielded = True
                                    yield piece
                    except httpx.HTTPError:
                        if yielded:
                            raise LLMError(
                                "The connection stopped while the AI was "
                                "answering. Please try again.",
                                status_code=503,
                            )
                        last_error = LLMError(ALL_BUSY_MESSAGE, status_code=503)
                        continue
                    if yielded:
                        return
                    last_error = LLMError(ALL_BUSY_MESSAGE, status_code=503)
        raise last_error or LLMError(ALL_BUSY_MESSAGE, status_code=503)

    @staticmethod
    def _read_text(response: httpx.Response) -> str:
        try:
            text = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("The AI provider sent an answer the app could not read.")
        if not text:
            raise LLMError("The AI provider sent an empty answer. Please try again.")
        return text
