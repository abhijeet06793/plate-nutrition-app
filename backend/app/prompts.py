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
    "Reply with ONE JSON object only. No markdown, no extra text. "
    "Never repeat the same point in two places: verdict, goodPoints, "
    "tips, swaps and quantityAnalysis.summary must each say something "
    "different, and summary must not repeat the verdict or food names."
)

PLATE_SCHEMA_HINT = """{
  "isFood": true,
  "title": "short meal name",
  "verdict": "one simple sentence about this meal",
  "score": 0-100 health score,
  "calories": number, "protein": grams, "carbs": grams,
  "fat": grams, "fibre": grams, "sugar": grams,
  "foods": [{"name": "...", "portion": "household measure, like 1 bowl or 2 roti",
             "note": "short note", "calories": number, "protein": grams,
             "quantityGrams": estimated grams of this food,
             "quantityBasis": "how you estimated the quantity, simple words"}],
  "quantityAnalysis": {
    "totalWeightGrams": total estimated grams of all food,
    "summary": "one simple sentence about the total quantity",
    "confidence": "low, medium, or high",
    "uncertainAbout": ["what is hard to know from the photo, simple words"]
  },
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


def plate_prompt(
    description: str | None,
    has_image: bool,
    correction: str | None = None,
) -> str:
    parts = []
    if has_image:
        parts.append("Look at the plate photo. Find every food you can see.")
    if description:
        parts.append(f'The person wrote this meal: "{description}".')
    if correction:
        parts.append(
            "The person says the last answer was wrong. "
            f'User correction (trust this over the photo): "{correction}". '
            "Use the photo and the correction together. If the correction "
            "says a food is not there, do not include that food. If the "
            "correction gives quantities, use those quantities."
        )
    parts.append(
        "Do a deep quantity analysis. For every food: count the pieces "
        "(for example roti, idli, eggs), look at how much of the plate it "
        "covers, the bowl or plate size, and how thick or deep it looks. "
        "From that, estimate the quantity in grams and in a household "
        "measure (1 bowl, 2 roti, 1 cup), say in simple words how you "
        "estimated it (quantityBasis), and give the calories and protein "
        "for that quantity. The food calories should add up to about the "
        "total calories, and the food grams should add up to about "
        "totalWeightGrams. Say how sure you are (confidence: low, medium, "
        "or high) and what is uncertain, for example hidden oil or food "
        "under other food. These quantities are a close guess, not exact."
    )
    parts.append(
        "Estimate the nutrition for the whole meal. Give a health score "
        "out of 100, good points, exactly 3 simple action tips, and 2 "
        "healthier swaps. If this is not food, set "
        '"isFood": false, give score 0, all numbers 0, empty lists, '
        "quantityAnalysis with totalWeightGrams 0 and confidence low, "
        "and a verdict asking for a clear plate photo."
    )
    parts.append(f"Answer with this JSON shape:\n{PLATE_SCHEMA_HINT}")
    return "\n\n".join(parts)


def fridge_prompt(
    ingredients: str | None, has_image: bool, image_count: int = 0,
    correction: str | None = None,
) -> str:
    parts = []
    count = image_count or (1 if has_image else 0)
    if count == 1:
        parts.append("Look at the fridge / ingredients photo. List the ingredients you can see.")
    elif count > 1:
        parts.append(
            f"Look at all {count} fridge / ingredients photos together. "
            "They show different shelves or parts of the same fridge. "
            "Combine the ingredients from every photo into one list. "
            "If the same ingredient is in more than one photo, list it "
            "only once. Do not miss ingredients from any photo."
        )
    if ingredients:
        parts.append(f"The person has these ingredients: {ingredients}.")
    if correction:
        parts.append(
            "The person says the ingredients found last time were wrong. "
            f'User correction (trust this over the photos): "{correction}". '
            "Use the photos and the correction together. If the correction "
            "says an ingredient is not there, do not use it."
        )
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
