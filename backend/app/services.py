"""End-to-end flow: prompt -> multimodal LLM -> validated JSON result.

If the model reply is not valid JSON in the required shape, the model
gets exactly one repair retry. After that the API returns a clear error.
The app never invents a result.
"""

from __future__ import annotations

import json
import re
from typing import AsyncIterator, Optional, TypeVar

from pydantic import BaseModel, ValidationError

from . import prompts
from .llm.base import ImageInput, LLMError, LLMProvider
from .schemas import FridgeResult, PlateResult

ResultT = TypeVar("ResultT", bound=BaseModel)


def _extract_json(text: str) -> dict:
    """Pull the JSON object out of a model reply (fences tolerated)."""
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found in the reply")
    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("the reply JSON is not an object")
    return data


async def _call_and_validate(
    provider: LLMProvider,
    user_prompt: str,
    image: Optional[ImageInput],
    schema: type[ResultT],
) -> ResultT:
    raw = await provider.complete(prompts.SYSTEM_PROMPT, user_prompt, image)
    try:
        return schema.model_validate(_extract_json(raw))
    except (ValueError, ValidationError) as first_error:
        # One repair retry: tell the model what was wrong, ask again.
        repair = prompts.repair_prompt(raw, str(first_error)[:500])
        raw_retry = await provider.complete(prompts.SYSTEM_PROMPT, repair, image)
        try:
            return schema.model_validate(_extract_json(raw_retry))
        except (ValueError, ValidationError):
            raise LLMError(
                "The AI answer was not in the right shape. "
                "Please try again with a clear photo or simple words."
            )


async def analyze_plate(
    provider: LLMProvider,
    description: Optional[str],
    image: Optional[ImageInput],
    correction: Optional[str] = None,
) -> PlateResult:
    prompt = prompts.plate_prompt(
        description, has_image=image is not None, correction=correction
    )
    return await _call_and_validate(provider, prompt, image, PlateResult)


async def fridge_meals(
    provider: LLMProvider,
    ingredients: Optional[str],
    image: Optional[ImageInput],
) -> FridgeResult:
    prompt = prompts.fridge_prompt(ingredients, has_image=image is not None)
    return await _call_and_validate(provider, prompt, image, FridgeResult)


async def _stream_and_validate(
    provider: LLMProvider,
    user_prompt: str,
    image: Optional[ImageInput],
    schema: type[ResultT],
) -> AsyncIterator[tuple[str, object]]:
    """Stream model text, then validate exactly like _call_and_validate.

    Yields ("progress", text_so_far) as pieces arrive and finally
    ("result", validated_object). Saving happens only after the final
    validated result, so streaming cannot save a half answer.
    """
    stream = getattr(provider, "stream_complete", None)
    if stream is None:
        yield ("progress", "")
        yield ("result", await _call_and_validate(provider, user_prompt, image, schema))
        return
    raw = ""
    async for piece in stream(prompts.SYSTEM_PROMPT, user_prompt, image):
        raw += piece
        yield ("progress", raw)
    try:
        yield ("result", schema.model_validate(_extract_json(raw)))
    except (ValueError, ValidationError) as first_error:
        # One repair retry, not streamed (same rule as normal flow).
        yield ("progress", raw)
        repair = prompts.repair_prompt(raw, str(first_error)[:500])
        raw_retry = await provider.complete(prompts.SYSTEM_PROMPT, repair, image)
        try:
            yield ("result", schema.model_validate(_extract_json(raw_retry)))
        except (ValueError, ValidationError):
            raise LLMError(
                "The AI answer was not in the right shape. "
                "Please try again with a clear photo or simple words."
            )


async def analyze_plate_stream(
    provider: LLMProvider,
    description: Optional[str],
    image: Optional[ImageInput],
    correction: Optional[str] = None,
) -> AsyncIterator[tuple[str, object]]:
    prompt = prompts.plate_prompt(
        description, has_image=image is not None, correction=correction
    )
    async for event in _stream_and_validate(provider, prompt, image, PlateResult):
        yield event


async def fridge_meals_stream(
    provider: LLMProvider,
    ingredients: Optional[str],
    image: Optional[ImageInput],
) -> AsyncIterator[tuple[str, object]]:
    prompt = prompts.fridge_prompt(ingredients, has_image=image is not None)
    async for event in _stream_and_validate(provider, prompt, image, FridgeResult):
        yield event
