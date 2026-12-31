"""API tests.

The FakeProvider below exists ONLY in these tests, so the test suite
never calls a real LLM and never needs an API key. The real app has no
fake results anywhere: without a configured model it returns HTTP 503.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Optional

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.llm.base import ImageInput, normalize_images
from backend.app.main import create_app

PLATE_JSON = {
    "isFood": True,
    "title": "Test Thali",
    "verdict": "A balanced test meal.",
    "score": 80,
    "calories": 600,
    "protein": 25,
    "carbs": 70,
    "fat": 18,
    "fibre": 9,
    "sugar": 6,
    "foods": [
        {
            "name": "Dal", "portion": "1 bowl", "note": "", "calories": 200,
            "protein": 12, "quantityGrams": 180,
            "quantityBasis": "One full bowl, about half the plate.",
        },
        {
            "name": "Rice", "portion": "1 cup", "note": "", "calories": 400,
            "protein": 13, "quantityGrams": 220,
            "quantityBasis": "One cup mound covering half the plate.",
        },
    ],
    "quantityAnalysis": {
        "totalWeightGrams": 400,
        "summary": "About 400g of food in total.",
        "confidence": "medium",
        "uncertainAbout": ["oil hidden in the dal"],
    },
    "goodPoints": ["Dal has protein."],
    "tips": ["Add salad.", "Drink water.", "Eat slowly."],
    "swaps": [{"instead": "White rice", "tryThis": "Brown rice", "why": "More fibre."}],
}

FRIDGE_JSON = {
    "ingredientsFound": ["eggs", "spinach"],
    "note": "",
    "meals": [
        {
            "name": "Spinach Egg Bhurji",
            "whyGood": "Eggs have protein. Spinach has iron.",
            "timeMinutes": 15,
            "calories": 280,
            "protein": 18,
            "ingredientsUsed": ["eggs", "spinach"],
            "steps": ["Heat oil.", "Add spinach.", "Add beaten eggs and stir."],
        }
    ],
}


class FakeProvider:
    """TEST-ONLY stand-in for a real LLM provider. Never used in the app."""

    name = "fake-test-only"
    model = "fake-model"

    def __init__(self):
        self.calls: list[str] = []
        self.image_counts: list[int] = []

    async def complete(
        self, system: str, user: str,
        image: Optional[ImageInput] = None,
        images: Optional[list[ImageInput]] = None,
    ) -> str:
        self.calls.append(user)
        self.image_counts.append(len(normalize_images(image, images)))
        if "not valid JSON" in user:
            return json.dumps(PLATE_JSON)  # repair retry succeeds
        if "REPAIR-ME" in user and len(self.calls) == 1:
            return "this is not json"
        if "healthy meals" in user:
            return json.dumps(FRIDGE_JSON)
        if "no rice" in user:
            # Correction trusted: corrected meal, different numbers.
            corrected = dict(PLATE_JSON)
            corrected["title"] = "Corrected Thali"
            corrected["calories"] = 450
            corrected["protein"] = 20
            return json.dumps(corrected)
        return json.dumps(PLATE_JSON)

    async def stream_complete(self, system, user, image=None, images=None):
        # TEST-ONLY: yield the same answer in small pieces.
        text = await self.complete(system, user, image, images=images)
        for index in range(0, len(text), 40):
            yield text[index:index + 40]


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    settings = Settings(
        llm_provider="openai_compatible",
        llm_model="fake-model",
        llm_api_key="test-secret-key",
        db_path=tmp_path / "test.db",
    )
    app = create_app(settings=settings, provider=FakeProvider())
    return TestClient(app)


def test_health_never_leaks_key(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["configured"] is True
    # Provider/model names are private: health shows readiness only.
    assert set(body) == {"ok", "configured"}
    assert "fake-model" not in response.text
    assert "test-secret-key" not in response.text


def test_analyze_plate_saves_history_and_today(client: TestClient):
    response = client.post(
        "/api/analyze-plate",
        data={"description": "dal and rice", "local_date": "2026-12-30"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Test Thali"
    assert body["calories"] == 600
    assert body["id"] >= 1

    history = client.get("/api/history").json()
    assert len(history) == 1
    assert history[0]["kind"] == "plate"
    assert history[0]["result"]["score"] == 80

    assert body["consumed"] is None  # user has not chosen yet
    assert history[0]["consumed"] is None

    # Not chosen yet: not counted in Today.
    today = client.get("/api/today", params={"local_date": "2026-12-30"}).json()
    assert today["calories"] == 0
    assert today["meals"] == 0
    assert today["goals"] == {"calories": 2000.0, "protein": 80.0}

    # User says "Yes, I ate it": now it counts.
    marked = client.post(
        f"/api/history/{body['id']}/consumption", json={"consumed": True}
    )
    assert marked.status_code == 200
    assert marked.json()["consumed"] is True
    today = client.get("/api/today", params={"local_date": "2026-12-30"}).json()
    assert today["calories"] == 600
    assert today["protein"] == 25
    assert today["meals"] == 1


def test_analyze_plate_with_image_upload(client: TestClient):
    response = client.post(
        "/api/analyze-plate",
        files={"image": ("plate.png", b"\x89PNG fake bytes", "image/png")},
        data={"local_date": "2026-12-30"},
    )
    assert response.status_code == 200
    history = client.get("/api/history").json()
    assert history[0]["imageDataUrl"].startswith("data:image/png;base64,")


def test_fridge_meals(client: TestClient):
    response = client.post(
        "/api/fridge-meals",
        data={"ingredients": "eggs, spinach", "local_date": "2026-12-30"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["meals"][0]["name"] == "Spinach Egg Bhurji"
    assert body["ingredientsFound"] == ["eggs", "spinach"]

    history = client.get("/api/history").json()
    assert history[0]["kind"] == "fridge"



def _fridge_client(tmp_path: Path):
    provider = FakeProvider()
    settings = Settings(
        llm_provider="openai_compatible", llm_model="fake-model",
        llm_api_key="test-secret-key", db_path=tmp_path / "fridge.db",
    )
    return TestClient(create_app(settings=settings, provider=provider)), provider


def test_fridge_three_photos_checked_together(tmp_path: Path):
    client, provider = _fridge_client(tmp_path)
    files = [
        ("images", (f"fridge{i}.png", b"\x89PNG fake bytes", "image/png"))
        for i in range(3)
    ]
    response = client.post(
        "/api/fridge-meals", files=files,
        data={"ingredients": "paneer", "local_date": "2026-12-31"},
    )
    assert response.status_code == 200
    assert response.json()["meals"][0]["name"] == "Spinach Egg Bhurji"
    # All 3 photos reached the provider in ONE call, prompt says combine.
    assert provider.image_counts == [3]
    assert "all 3 fridge" in provider.calls[0]
    assert "only once" in provider.calls[0]
    history = client.get("/api/history").json()
    assert history[0]["kind"] == "fridge"
    assert history[0]["imageDataUrl"].startswith("data:image/png;base64,")


def test_fridge_stream_three_photos(tmp_path: Path):
    client, provider = _fridge_client(tmp_path)
    files = [
        ("images", (f"fridge{i}.jpg", b"fake-jpeg", "image/jpeg"))
        for i in range(3)
    ]
    response = client.post("/api/fridge-meals/stream", files=files, data={})
    assert response.status_code == 200
    assert "event: result" in response.text
    assert provider.image_counts == [3]


def test_fridge_more_than_three_photos_rejected(tmp_path: Path):
    client, provider = _fridge_client(tmp_path)
    files = [
        ("images", (f"fridge{i}.png", b"\x89PNG fake", "image/png"))
        for i in range(4)
    ]
    response = client.post("/api/fridge-meals", files=files, data={})
    assert response.status_code == 422
    assert "at most 3" in response.json()["detail"]
    assert provider.calls == []  # AI never called
    stream = client.post("/api/fridge-meals/stream", files=files, data={})
    assert stream.status_code == 422


def test_fridge_single_photo_still_works(tmp_path: Path):
    client, provider = _fridge_client(tmp_path)
    response = client.post(
        "/api/fridge-meals",
        files={"image": ("fridge.png", b"\x89PNG fake", "image/png")},
        data={},
    )
    assert response.status_code == 200
    assert provider.image_counts == [1]


def test_fridge_speak_and_multi_photo_ui_present(client: TestClient):
    html = client.get("/").text
    # Clearly visible Speak next to fridge ingredients text.
    assert 'data-mic="fridge-text"' in html
    assert "Speak ingredients" in html
    assert html.index("Speak ingredients") < html.index('id="fridge-text"')
    # Up to 3 photos selectable at once.
    assert 'id="fridge-photo"' in html and "multiple" in html
    assert "up to 3" in html
    js = client.get("/app.js").text
    assert "MAX_FRIDGE_PHOTOS = 3" in js
    assert "data-fridge-retake" in js and "data-fridge-remove" in js

def test_goals_round_trip_and_delete(client: TestClient):
    put = client.put("/api/goals", json={"calories": 1800, "protein": 90})
    assert put.status_code == 200
    assert client.get("/api/goals").json() == {"calories": 1800.0, "protein": 90.0}

    created = client.post(
        "/api/analyze-plate", data={"description": "khichdi"}
    ).json()
    deleted = client.delete(f"/api/history/{created['id']}")
    assert deleted.status_code == 200
    assert client.get("/api/history").json() == []
    assert client.delete("/api/history/9999").status_code == 404


def test_repair_retry_on_invalid_json(client: TestClient):
    response = client.post(
        "/api/analyze-plate", data={"description": "REPAIR-ME thali"}
    )
    assert response.status_code == 200
    assert response.json()["title"] == "Test Thali"


def test_validation_error_when_no_image_or_text(client: TestClient):
    assert client.post("/api/analyze-plate", data={}).status_code == 422
    assert client.post("/api/fridge-meals", data={}).status_code == 422
    bad_type = client.post(
        "/api/analyze-plate",
        files={"image": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_type.status_code == 422


def test_missing_config_returns_503(tmp_path: Path):
    settings = Settings(
        llm_provider="", llm_model="", llm_api_key="", db_path=tmp_path / "t.db"
    )
    unconfigured = TestClient(create_app(settings=settings, provider=None))

    health = unconfigured.get("/api/health").json()
    assert health["configured"] is False

    response = unconfigured.post(
        "/api/analyze-plate", data={"description": "dal and rice"}
    )
    assert response.status_code == 503
    assert "not set up" in response.json()["error"]
    # Nothing fake was saved.
    assert unconfigured.get("/api/history").json() == []


def make_client(tmp_path: Path, **overrides) -> TestClient:
    settings = Settings(
        llm_provider="openai_compatible",
        llm_model="fake-model",
        llm_api_key="test-secret-key",
        db_path=tmp_path / "test.db",
        **overrides,
    )
    return TestClient(create_app(settings=settings, provider=FakeProvider()))


def test_api_is_open_without_access_code(tmp_path: Path):
    client = make_client(tmp_path)
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/history").status_code == 200
    created = client.post("/api/analyze-plate", data={"description": "dal"})
    assert created.status_code == 200


def test_rate_limit_on_ai_endpoints(tmp_path: Path):
    limited = make_client(tmp_path, ai_rate_limit_per_hour=2)

    for _ in range(2):
        ok = limited.post("/api/analyze-plate", data={"description": "dal"})
        assert ok.status_code == 200
    # Third AI call in the same hour is refused, with a simple message.
    refused = limited.post("/api/fridge-meals", data={"ingredients": "eggs"})
    assert refused.status_code == 429
    assert "Too many" in refused.json()["error"]
    # Non-AI calls are not limited.
    assert limited.get("/api/history").status_code == 200


def test_vercel_entrypoint_exports_app(tmp_path: Path, monkeypatch):
    """api/index.py must export a working FastAPI app for Vercel."""
    import importlib.util

    # Point the import-time app at a throwaway database, like Vercel /tmp.
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "vercel.db"))
    monkeypatch.setenv("VERCEL", "1")
    entry = Path(__file__).resolve().parents[2] / "api" / "index.py"
    spec = importlib.util.spec_from_file_location("vercel_entry", entry)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    client = TestClient(module.app)
    health = client.get("/api/health")
    assert health.status_code == 200
    assert "api_key" not in health.text.lower()
    assert client.get("/").status_code == 200  # frontend is served too


def test_not_consumed_excluded_from_today_and_dashboard(client: TestClient):
    created = client.post(
        "/api/analyze-plate",
        data={"description": "burger", "local_date": "2026-12-31"},
    ).json()
    client.post(f"/api/history/{created['id']}/consumption", json={"consumed": False})
    today = client.get("/api/today", params={"local_date": "2026-12-31"}).json()
    assert today["calories"] == 0 and today["meals"] == 0
    dash = client.get("/api/dashboard", params={"local_date": "2026-12-31"}).json()
    assert dash["weekCalories"] == 0 and dash["weekMeals"] == 0
    assert client.get("/api/history").json()[0]["consumed"] is False
    # Changing the choice later works both ways.
    client.post(f"/api/history/{created['id']}/consumption", json={"consumed": True})
    dash = client.get("/api/dashboard", params={"local_date": "2026-12-31"}).json()
    assert dash["today"]["calories"] == 600


def test_dashboard_weekly_aggregation(client: TestClient):
    # 600 cal on 2026-12-29 and 2026-12-31, both consumed.
    for day in ("2026-12-29", "2026-12-31"):
        created = client.post(
            "/api/analyze-plate", data={"description": "thali", "local_date": day}
        ).json()
        client.post(f"/api/history/{created['id']}/consumption", json={"consumed": True})
    # Fridge ideas never count, even on the same day.
    client.post("/api/fridge-meals", data={"ingredients": "eggs", "local_date": "2026-12-31"})

    dash = client.get("/api/dashboard", params={"local_date": "2026-12-31"}).json()
    assert len(dash["days"]) == 7
    assert dash["days"][0]["localDate"] == "2026-12-25"
    assert dash["days"][-1]["localDate"] == "2026-12-31"
    by_day = {d["localDate"]: d for d in dash["days"]}
    assert by_day["2026-12-29"]["calories"] == 600
    assert by_day["2026-12-30"]["calories"] == 0
    assert dash["today"]["calories"] == 600 and dash["today"]["meals"] == 1
    assert dash["weekCalories"] == 1200
    assert dash["weekProtein"] == 50
    assert dash["weekMeals"] == 2
    assert dash["averageCalories"] == pytest.approx(600)  # average on logged days
    assert dash["goals"] == {"calories": 2000.0, "protein": 80.0}


def test_consumption_errors(client: TestClient):
    assert client.post(
        "/api/history/9999/consumption", json={"consumed": True}
    ).status_code == 404
    fridge = client.post(
        "/api/fridge-meals", data={"ingredients": "eggs", "local_date": "2026-12-31"}
    ).json()
    assert client.post(
        f"/api/history/{fridge['id']}/consumption", json={"consumed": True}
    ).status_code == 422


def test_migration_old_rows_default_consumed(tmp_path: Path):
    """A database from before the consumed column keeps old behaviour."""
    import sqlite3

    db_path = tmp_path / "old.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE scans (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
            local_date TEXT NOT NULL, created_at TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '', calories REAL NOT NULL DEFAULT 0,
            protein REAL NOT NULL DEFAULT 0, score REAL,
            image_data_url TEXT, result_json TEXT NOT NULL)"""
    )
    conn.execute(
        "INSERT INTO scans (kind, local_date, created_at, title, calories,"
        " protein, score, result_json) VALUES ('plate', '2026-12-30',"
        " '2026-12-30T10:00:00+00:00', 'Old thali', 500, 20, 70, '{}')"
    )
    conn.commit()
    conn.close()

    settings = Settings(
        llm_provider="openai_compatible", llm_model="fake-model",
        llm_api_key="test-secret-key", db_path=db_path,
    )
    migrated = TestClient(create_app(settings=settings, provider=FakeProvider()))
    history = migrated.get("/api/history").json()
    assert history[0]["consumed"] is True  # old scan still counts
    today = migrated.get("/api/today", params={"local_date": "2026-12-30"}).json()
    assert today["calories"] == 500 and today["meals"] == 1


# --- OpenRouter 503 resilience: retry + free-model fallback ---

def _mock_provider(handler, model="openrouter/free"):
    import httpx as _httpx
    from backend.app.llm.openai_compatible import OpenAICompatibleProvider

    async def no_sleep(_seconds):
        return None

    return OpenAICompatibleProvider(
        model=model, api_key="test-key",
        base_url="https://openrouter.ai/api/v1", timeout=30,
        _transport=_httpx.MockTransport(handler), _sleep=no_sleep,
    )


def _ok_response():
    import httpx as _httpx
    return _httpx.Response(
        200, json={"choices": [{"message": {"content": '{"ok": true}'}}]}
    )


def test_provider_retries_503_then_succeeds():
    import asyncio
    import httpx as _httpx

    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return _httpx.Response(503, json={"error": "busy"})
        return _ok_response()

    provider = _mock_provider(handler)
    text = asyncio.run(provider.complete("sys", "user"))
    assert text == '{"ok": true}'
    assert len(calls) == 3


def test_provider_falls_back_to_free_vision_model():
    import asyncio
    import json as _json
    import httpx as _httpx

    models = []

    def handler(request):
        model = _json.loads(request.content)["model"]
        models.append(model)
        if model == "openrouter/free":
            return _httpx.Response(503, json={"error": "busy"})
        return _ok_response()

    provider = _mock_provider(handler)
    text = asyncio.run(provider.complete("sys", "user"))
    assert text == '{"ok": true}'
    assert models[:3] == ["openrouter/free"] * 3
    assert models[3] == "google/gemma-4-31b-it:free"


def test_provider_all_busy_gives_simple_error():
    import asyncio
    import httpx as _httpx
    import pytest as _pytest
    from backend.app.llm.base import LLMError

    def handler(request):
        return _httpx.Response(503, json={"error": "busy"})

    provider = _mock_provider(handler)
    with _pytest.raises(LLMError) as excinfo:
        asyncio.run(provider.complete("sys", "user"))
    assert "AI is busy" in excinfo.value.message
    assert "wait 1 minute" in excinfo.value.message


def test_provider_fallback_404_moves_to_next_model():
    import asyncio
    import json as _json
    import httpx as _httpx

    models = []

    def handler(request):
        model = _json.loads(request.content)["model"]
        models.append(model)
        if model in ("openrouter/free", "google/gemma-4-31b-it:free"):
            return _httpx.Response(404, json={"error": "no endpoints"})
        return _ok_response()

    provider = _mock_provider(handler)
    assert asyncio.run(provider.complete("sys", "user")) == '{"ok": true}'
    assert models[-1] == "google/gemma-4-26b-a4b-it:free"


# --- Retry + correction + quantity depth analysis ---

def test_quantity_analysis_in_result_and_history(client: TestClient):
    body = client.post(
        "/api/analyze-plate", data={"description": "dal and rice"}
    ).json()
    assert body["quantityAnalysis"]["totalWeightGrams"] == 400
    assert body["quantityAnalysis"]["confidence"] == "medium"
    assert body["quantityAnalysis"]["uncertainAbout"] == ["oil hidden in the dal"]
    dal = body["foods"][0]
    assert dal["quantityGrams"] == 180
    assert "half the plate" in dal["quantityBasis"]
    history = client.get("/api/history").json()
    assert history[0]["result"]["quantityAnalysis"]["totalWeightGrams"] == 400
    assert history[0]["description"] == "dal and rice"


def test_old_result_without_quantity_still_valid():
    from backend.app.schemas import PlateResult

    old = {
        "isFood": True, "title": "Old", "score": 70, "calories": 500,
        "protein": 20, "carbs": 60, "fat": 15, "fibre": 8, "sugar": 5,
        "foods": [{"name": "Dal", "portion": "1 bowl", "calories": 200,
                   "protein": 12}],
    }
    result = PlateResult.model_validate(old)
    assert result.quantityAnalysis is None
    assert result.foods[0].quantityGrams is None
    # Odd confidence words are cleaned, not rejected.
    weird = dict(old, quantityAnalysis={"confidence": "Very Sure"})
    assert PlateResult.model_validate(weird).quantityAnalysis.confidence == "medium"


def test_correction_on_analyze_is_trusted(tmp_path: Path):
    provider = FakeProvider()
    settings = Settings(
        llm_provider="openai_compatible", llm_model="fake-model",
        llm_api_key="test-secret-key", db_path=tmp_path / "test.db",
    )
    client = TestClient(create_app(settings=settings, provider=provider))
    body = client.post(
        "/api/analyze-plate",
        data={"description": "thali",
              "correction": "2 roti, 1 bowl dal, no rice"},
    ).json()
    assert body["title"] == "Corrected Thali"
    assert body["calories"] == 450
    assert any("trust this over the photo" in call for call in provider.calls)
    assert client.get("/api/history").json()[0]["correction"] == (
        "2 roti, 1 bowl dal, no rice"
    )


def test_retry_updates_same_scan_and_keeps_consumed(client: TestClient):
    created = client.post(
        "/api/analyze-plate",
        data={"description": "dal and rice", "local_date": "2026-12-31"},
    ).json()
    client.post(f"/api/history/{created['id']}/consumption", json={"consumed": True})
    today = client.get("/api/today", params={"local_date": "2026-12-31"}).json()
    assert today["calories"] == 600

    # Plain retry: same id, same date, consumed choice kept.
    retried = client.post(f"/api/history/{created['id']}/retry", data={})
    assert retried.status_code == 200
    body = retried.json()
    assert body["id"] == created["id"]
    assert body["localDate"] == "2026-12-31"
    assert body["consumed"] is True
    assert len(client.get("/api/history").json()) == 1

    # Retry with correction: numbers update, dashboard follows, still 1 meal.
    fixed = client.post(
        f"/api/history/{created['id']}/retry",
        data={"correction": "2 roti, 1 bowl dal, no rice"},
    ).json()
    assert fixed["title"] == "Corrected Thali"
    assert fixed["calories"] == 450
    assert fixed["consumed"] is True
    today = client.get("/api/today", params={"local_date": "2026-12-31"}).json()
    assert today["calories"] == 450 and today["meals"] == 1
    history = client.get("/api/history").json()
    assert history[0]["correction"] == "2 roti, 1 bowl dal, no rice"


def test_retry_with_saved_photo(client: TestClient):
    created = client.post(
        "/api/analyze-plate",
        files={"image": ("plate.png", b"\x89PNG fake bytes", "image/png")},
    ).json()
    retried = client.post(f"/api/history/{created['id']}/retry", data={})
    assert retried.status_code == 200
    assert retried.json()["id"] == created["id"]
    # Saved photo is still there after retry.
    assert client.get("/api/history").json()[0]["imageDataUrl"].startswith(
        "data:image/png;base64,"
    )


def test_retry_errors(client: TestClient):
    assert client.post("/api/history/9999/retry", data={}).status_code == 404
    fridge = client.post(
        "/api/fridge-meals", data={"ingredients": "eggs"}
    ).json()
    # Fridge retry is now supported (ingredients wrong -> correct it).
    assert client.post(
        f"/api/history/{fridge['id']}/retry", data={}
    ).status_code == 200


# ------------------------------------------------------- speech to text

def test_transcribe_returns_text(tmp_path: Path):
    seen = {}

    async def fake_transcriber(data, filename, content_type):
        seen.update(data=data, filename=filename, content_type=content_type)
        return "2 roti, 1 bowl dal"

    settings = Settings(
        llm_provider="openai_compatible", llm_model="fake-model",
        llm_api_key="test-secret-key", db_path=tmp_path / "test.db",
    )
    app = create_app(
        settings=settings, provider=FakeProvider(),
        transcriber=fake_transcriber,
    )
    with TestClient(app) as voice_client:
        response = voice_client.post(
            "/api/transcribe",
            files={"audio": ("voice.m4a", b"fake-audio", "audio/mp4")},
        )
    assert response.status_code == 200
    assert response.json() == {"text": "2 roti, 1 bowl dal"}
    assert seen["content_type"] == "audio/mp4"  # iPhone Safari format


def test_transcribe_validation(client: TestClient):
    bad = client.post(
        "/api/transcribe",
        files={"audio": ("voice.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 422
    empty = client.post(
        "/api/transcribe",
        files={"audio": ("voice.webm", b"", "audio/webm")},
    )
    assert empty.status_code == 422


def test_stt_groq_request_and_errors():
    import asyncio

    import httpx

    from backend.app import stt
    from backend.app.llm.base import LLMError, LLMNotConfigured

    settings = Settings(
        llm_provider="openai_compatible", llm_model="qwen/qwen3.8-27b",
        llm_api_key="test-secret-key",
        llm_base_url="https://api.groq.com/openai/v1",
    )
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = request.content
        return httpx.Response(200, json={"text": "ek katori dal"})

    text = asyncio.run(stt.transcribe_audio(
        settings, b"audio-bytes", "voice.webm", "audio/webm",
        _transport=httpx.MockTransport(handler),
    ))
    assert text == "ek katori dal"
    assert captured["url"].endswith("/audio/transcriptions")
    assert b"whisper-large-v3-turbo" in captured["body"]
    assert b"language" not in captured["body"]  # auto-detect Hindi/Hinglish

    def busy(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "busy"})

    with pytest.raises(LLMError):
        asyncio.run(stt.transcribe_audio(
            settings, b"audio-bytes", "voice.webm", "audio/webm",
            _transport=httpx.MockTransport(busy),
        ))

    not_groq = Settings(
        llm_provider="openai_compatible", llm_model="some-model",
        llm_api_key="test-secret-key",
        llm_base_url="https://openrouter.ai/api/v1",
    )
    with pytest.raises(LLMNotConfigured):
        asyncio.run(stt.transcribe_audio(
            not_groq, b"audio-bytes", "voice.webm", "audio/webm",
        ))


def test_analyze_plate_stream_progress_then_saved_result(client: TestClient):
    response = client.post(
        "/api/analyze-plate/stream",
        data={"description": "dal and rice", "local_date": "2026-12-31"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: status" in response.text
    assert "event: progress" in response.text
    assert '"title": "Test Thali"' in response.text  # live partial field
    assert "event: result" in response.text
    # Saved exactly once, same as the normal endpoint.
    history = client.get("/api/history").json()
    assert len(history) == 1
    assert history[0]["result"]["title"] == "Test Thali"


def test_retry_stream_updates_same_scan(client: TestClient):
    created = client.post(
        "/api/analyze-plate",
        data={"description": "dal and rice", "local_date": "2026-12-31"},
    ).json()
    response = client.post(
        f"/api/history/{created['id']}/retry/stream",
        data={"correction": "2 roti, dal, no rice"},
    )
    assert response.status_code == 200
    assert "event: result" in response.text
    assert "Corrected Thali" in response.text
    history = client.get("/api/history").json()
    assert len(history) == 1
    assert history[0]["id"] == created["id"]


def test_provider_stream_parses_sse_pieces():
    import httpx
    from backend.app.llm.openai_compatible import OpenAICompatibleProvider

    def sse_piece(text):
        return 'data: ' + json.dumps(
            {'choices': [{'delta': {'content': text}}]}
        ) + chr(10) + chr(10)

    body = sse_piece('{"ok":') + sse_piece(' true}') + 'data: [DONE]' + chr(10) + chr(10)

    def handler(request):
        request.read()
        assert b'"stream":true' in request.content
        return httpx.Response(
            200, text=body, headers={"content-type": "text/event-stream"}
        )

    provider = OpenAICompatibleProvider(
        model="qwen/qwen3.8-27b", api_key="k",
        base_url="https://api.groq.com/openai/v1", timeout=10,
        _transport=httpx.MockTransport(handler),
    )

    async def collect():
        return [piece async for piece in provider.stream_complete("s", "u")]

    assert "".join(asyncio.run(collect())) == '{"ok": true}'


# --- UX fixes: prediction save, fridge correction, ate meal, dashboard ---

def test_prediction_confirmed_is_saved(client: TestClient):
    created = client.post("/api/analyze-plate", data={"description": "dal"}).json()
    assert created["predictionConfirmed"] is False
    marked = client.post(f"/api/history/{created['id']}/prediction", json={"confirmed": True})
    assert marked.status_code == 200
    assert marked.json()["result"]["predictionConfirmed"] is True
    assert client.get("/api/history").json()[0]["result"]["predictionConfirmed"] is True
    # Retry makes a new prediction, so confirmation resets.
    client.post(f"/api/history/{created['id']}/retry", data={})
    assert client.get("/api/history").json()[0]["result"]["predictionConfirmed"] is False
    assert client.post("/api/history/9999/prediction", json={"confirmed": True}).status_code == 404


def test_dashboard_logged_average_pending_and_calories_left(client: TestClient):
    created = client.post("/api/analyze-plate", data={"description": "thali", "local_date": "2026-12-31"}).json()
    dash = client.get("/api/dashboard", params={"local_date": "2026-12-31"}).json()
    assert dash["pendingMeals"] == 1
    assert dash["caloriesLeft"] == 2000
    assert dash["loggedDays"] == 0
    client.post(f"/api/history/{created['id']}/consumption", json={"consumed": True})
    dash = client.get("/api/dashboard", params={"local_date": "2026-12-31"}).json()
    assert dash["pendingMeals"] == 0
    assert dash["loggedDays"] == 1
    assert dash["averageCalories"] == 600  # logged days only, not /7
    assert dash["caloriesLeft"] == 1400


def test_fridge_retry_with_correction_and_ate_meal(client: TestClient):
    fridge = client.post("/api/fridge-meals", data={"ingredients": "eggs, spinach", "local_date": "2026-12-31"}).json()
    retried = client.post(f"/api/history/{fridge['id']}/retry", data={"correction": "no spinach, only eggs and paneer"})
    assert retried.status_code == 200
    assert retried.json()["id"] == fridge["id"]
    assert retried.json()["meals"][0]["name"] == "Spinach Egg Bhurji"
    history = client.get("/api/history").json()
    assert len(history) == 1 and history[0]["kind"] == "fridge"
    assert history[0]["correction"] == "no spinach, only eggs and paneer"
    # I ate this meal: logs a consumed plate scan counted in dashboard.
    ate = client.post(f"/api/history/{fridge['id']}/ate-meal", json={"mealIndex": 0, "localDate": "2026-12-31"})
    assert ate.status_code == 200
    assert ate.json()["consumed"] is True
    assert ate.json()["calories"] == 280
    dash = client.get("/api/dashboard", params={"local_date": "2026-12-31"}).json()
    assert dash["today"]["calories"] == 280 and dash["today"]["meals"] == 1
    assert client.post(f"/api/history/{fridge['id']}/ate-meal", json={"mealIndex": 9}).status_code == 422


def test_ux_ui_markers(client: TestClient):
    html = client.get("/").text
    assert "Food predicted correctly" not in html  # rendered by JS
    assert "Add anything photo may miss" in html
    assert "Take photo" in html and "Choose photo" in html
    assert "Tap Speak, talk, tap Stop. Words will come in the box." in html
    assert "checked together" in html
    assert "hero-today" not in html and "data-shortcut" not in html
    assert "Scan your plate" in html and "Scan your fridge" in html
    assert ">Scan Fridge</button>" in html
    # Today/goals moved out of History into Dashboard.
    history_section = html.split('id="view-history"')[1].split('id="view-dashboard"')[0]
    assert "today-calories" not in history_section
    assert "calorie-goal" in html.split('id="view-dashboard"')[1]
    js = client.get("/app.js").text
    for marker in ("See details", "Scan another plate", "Did you eat it",
                   "I ate this meal", "Ingredients wrong", "average on logged days",
                   "Calories left", "Scan your first plate", "Try again"):
        assert marker in js or marker in html, marker
    assert "letters" not in js
