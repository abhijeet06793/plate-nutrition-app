"""Data shapes for the API.

The LLM must return JSON in exactly these shapes. Pydantic checks every
field before anything is saved or shown, so a bad model reply can never
reach the user as a result.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FoodItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    portion: str = ""
    note: str = ""
    calories: float = Field(ge=0)
    protein: float = Field(ge=0)
    # Quantity depth analysis: how much of this food, in grams, and how
    # that amount was estimated (piece count, plate coverage, bowl size).
    # Optional so old saved results without these fields still load.
    quantityGrams: Optional[float] = Field(default=None, ge=0)
    quantityBasis: str = ""


class QuantityAnalysis(BaseModel):
    """How much food there is in total, and how sure the model is."""

    model_config = ConfigDict(extra="ignore")

    totalWeightGrams: Optional[float] = Field(default=None, ge=0)
    summary: str = ""
    confidence: str = "medium"  # low / medium / high
    uncertainAbout: list[str] = []

    @field_validator("confidence", mode="before")
    @classmethod
    def _clean_confidence(cls, value):
        text = str(value or "medium").strip().lower()
        return text if text in ("low", "medium", "high") else "medium"


class Swap(BaseModel):
    model_config = ConfigDict(extra="ignore")

    instead: str
    tryThis: str
    why: str = ""


class PlateResult(BaseModel):
    """Structured result of analysing one plate (photo and/or words)."""

    model_config = ConfigDict(extra="ignore")

    isFood: bool = True
    title: str
    verdict: str = ""
    score: float = Field(ge=0, le=100)
    calories: float = Field(ge=0)
    protein: float = Field(ge=0)
    carbs: float = Field(ge=0)
    fat: float = Field(ge=0)
    fibre: float = Field(ge=0)
    sugar: float = Field(ge=0)
    foods: list[FoodItem] = []
    quantityAnalysis: Optional[QuantityAnalysis] = None
    goodPoints: list[str] = []
    tips: list[str] = []
    swaps: list[Swap] = []
    # Saved when user taps Yes, correct. Not asked from the model.
    predictionConfirmed: bool = False


class MealIdea(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    whyGood: str = ""
    timeMinutes: float = Field(ge=0)
    calories: float = Field(ge=0)
    protein: float = Field(ge=0)
    ingredientsUsed: list[str] = []
    steps: list[str] = []


class FridgeResult(BaseModel):
    """Structured result of fridge ingredients -> healthy meal ideas."""

    model_config = ConfigDict(extra="ignore")

    ingredientsFound: list[str] = []
    note: str = ""
    meals: list[MealIdea] = []


class SavedPlateResult(PlateResult):
    id: int
    localDate: str
    createdAt: str
    # True = ate it, False = not eating, None = user has not chosen yet.
    consumed: Optional[bool] = None


class SavedFridgeResult(FridgeResult):
    id: int
    localDate: str
    createdAt: str


class HistoryItem(BaseModel):
    id: int
    kind: str  # "plate" or "fridge"
    localDate: str
    createdAt: str
    imageDataUrl: Optional[str] = None
    consumed: Optional[bool] = None
    description: Optional[str] = None
    correction: Optional[str] = None
    result: dict


class Goals(BaseModel):
    calories: float = Field(ge=500, le=10000)
    protein: float = Field(ge=10, le=500)


class TodaySummary(BaseModel):
    localDate: str
    calories: float
    protein: float
    meals: int
    goals: Goals


class HealthResponse(BaseModel):
    ok: bool = True
    configured: bool


class ConsumptionRequest(BaseModel):
    consumed: bool


class PredictionRequest(BaseModel):
    confirmed: bool


class AteMealRequest(BaseModel):
    mealIndex: int = Field(ge=0)
    localDate: Optional[str] = None


class TranscribeResponse(BaseModel):
    text: str


class DayTotals(BaseModel):
    localDate: str
    calories: float
    protein: float
    meals: int


class DashboardSummary(BaseModel):
    """Today and the last 7 days. Only consumed food is counted."""

    localDate: str
    today: DayTotals
    days: list[DayTotals]
    weekCalories: float
    weekProtein: float
    weekMeals: int
    averageCalories: float
    averageProtein: float
    loggedDays: int = 0
    pendingMeals: int = 0
    caloriesLeft: float = 0
    goals: Goals
