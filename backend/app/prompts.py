"""Prompts sent to the multimodal LLM.

The model must answer with one JSON object only, in simple English.
The backend validates that JSON with Pydantic (see schemas.py).
"""

SYSTEM_PROMPT = (
    "You are a careful nutrition assistant. You look at a food photo and/or "
    "read the person's words. You answer in very simple English: short "
    "sentences, no hard words. If you must use a hard word, explain it in "
    "easy words in the same sentence. Nutrition numbers from a photo or "
    "words are a close guess, never a medical report. "
    "Reply with ONE JSON object only. No markdown, no extra text."
)

PLATE_SCHEMA_HINT = """{
  "isFood": true,
  "title": "short meal name",
  "verdict": "one simple sentence about this meal",
  "score": 0-100 health score,
  "calories": number, "protein": grams, "carbs": grams,
  "fat": grams, "fibre": grams, "sugar": grams,
  "foods": [{"name": "...", "portion": "about how much", "note": "short note",
             "calories": number, "protein": grams}],
  "goodPoints": ["simple good point", "..."],
  "tips": ["action tip 1", "action tip 2", "action tip 3"],
  "swaps": [{"instead": "...", "tryThis": "...", "why": "simple reason"}]
}"""

FRIDGE_SCHEMA_HINT = """{
  "ingredientsFound": ["ingredient", "..."],
  "note": "one simple sentence, or empty",
  "meals": [{
    "name": "meal name", "whyGood": "why it is healthy, simple words",
    "timeMinutes": number, "calories": number, "protein": grams,
    "ingredientsUsed": ["..."],
    "steps": ["easy step 1", "easy step 2", "..."]
  }]
}"""


def plate_prompt(description: str | None, has_image: bool) -> str:
    parts = []
    if has_image:
        parts.append("Look at the plate photo. Find every food you can see.")
    if description:
        parts.append(f'The person wrote this meal: "{description}".')
    parts.append(
        "Estimate the portion of each food and the nutrition for the whole "
        "meal. Give a health score out of 100, good points, exactly 3 simple "
        "action tips, and 2 healthier swaps. If this is not food, set "
        '"isFood": false, give score 0, all numbers 0, empty lists, and a '
        "verdict asking for a clear plate photo."
    )
    parts.append(f"Answer with this JSON shape:\n{PLATE_SCHEMA_HINT}")
    return "\n\n".join(parts)


def fridge_prompt(ingredients: str | None, has_image: bool) -> str:
    parts = []
    if has_image:
        parts.append("Look at the fridge / ingredients photo. List the ingredients you can see.")
    if ingredients:
        parts.append(f"The person has these ingredients: {ingredients}.")
    parts.append(
        "Suggest exactly 3 healthy meals that can really be made from these "
        "ingredients. Common kitchen basics like salt, oil, water and spices "
        "are allowed. For each meal give time, calories, protein, the "
        "ingredients used, and easy cooking steps in simple English."
    )
    parts.append(f"Answer with this JSON shape:\n{FRIDGE_SCHEMA_HINT}")
    return "\n\n".join(parts)


def repair_prompt(bad_output: str, error_summary: str) -> str:
    return (
        "Your last answer was not valid JSON in the required shape.\n"
        f"Problem: {error_summary}\n"
        f"Your last answer was:\n{bad_output[:4000]}\n\n"
        "Reply again with ONE valid JSON object only, in the same shape as "
        "before. No markdown, no extra text."
    )
