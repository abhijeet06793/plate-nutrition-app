"""LLM provider abstraction.

One small interface, three real providers. The owner picks the provider
and model later in .env; the rest of the app never changes.
"""

from .base import ImageInput, LLMError, LLMNotConfigured, LLMProvider, normalize_images
from .factory import get_provider

__all__ = [
    "ImageInput",
    "LLMError",
    "LLMNotConfigured",
    "LLMProvider",
    "get_provider",
    "normalize_images",
]
