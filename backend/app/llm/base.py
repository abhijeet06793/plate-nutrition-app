"""Shared types for every LLM provider."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import AsyncIterator, Optional, Protocol


class LLMNotConfigured(Exception):
    """Provider/model/key missing in .env. The API returns HTTP 503."""


class LLMError(Exception):
    """The provider call failed. Message is safe to show to the user."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class ImageInput:
    data: bytes
    mime_type: str  # e.g. "image/jpeg"

    @property
    def base64_data(self) -> str:
        return base64.b64encode(self.data).decode("ascii")

    @property
    def data_url(self) -> str:
        return f"data:{self.mime_type};base64,{self.base64_data}"


class LLMProvider(Protocol):
    """Every provider implements this one method.

    It sends the system prompt, the user prompt and an optional image to a
    multimodal model and returns the model's raw text reply.
    """

    name: str
    model: str

    async def complete(
        self, system: str, user: str, image: Optional[ImageInput] = None
    ) -> str:
        ...

    # Optional: providers that can stream implement this too.
    # services.py checks with getattr, so it is not required.
    def stream_complete(
        self, system: str, user: str, image: Optional[ImageInput] = None
    ) -> AsyncIterator[str]:
        ...


def provider_http_error(status: int) -> LLMError:
    """Turn a provider HTTP status into a clear, safe error message."""
    if status in (401, 403):
        return LLMError(
            "The AI provider did not accept the API key. "
            "Please check LLM_API_KEY in the .env file."
        )
    if status == 404:
        return LLMError(
            "The AI provider could not find this model. "
            "Please check LLM_MODEL and LLM_BASE_URL in the .env file."
        )
    if status == 429:
        return LLMError(
            "The AI provider is busy or the limit is over. "
            "Please wait a little and try again.",
            status_code=503,
        )
    return LLMError(
        f"The AI provider gave an error (code {status}). Please try again."
    )
