"""Build the configured provider, or fail clearly if .env is incomplete."""

from __future__ import annotations

from ..config import Settings
from .anthropic import AnthropicProvider
from .base import LLMNotConfigured, LLMProvider
from .gemini import GeminiProvider
from .openai_compatible import OpenAICompatibleProvider

NOT_CONFIGURED_MESSAGE = (
    "The AI model is not set up yet. Please add LLM_PROVIDER, LLM_MODEL "
    "and LLM_API_KEY in the .env file, then restart the app."
)

_PROVIDERS = {
    "openai_compatible": OpenAICompatibleProvider,
    "gemini": GeminiProvider,
    "anthropic": AnthropicProvider,
}


def get_provider(settings: Settings) -> LLMProvider:
    if not settings.is_configured:
        raise LLMNotConfigured(NOT_CONFIGURED_MESSAGE)
    provider_class = _PROVIDERS[settings.provider]
    return provider_class(
        model=settings.llm_model.strip(),
        api_key=settings.llm_api_key.strip(),
        base_url=settings.base_url,
        timeout=settings.llm_timeout_seconds,
    )
