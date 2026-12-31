"""API tests.

The FakeProvider below exists ONLY in these tests, so the test suite
never calls a real LLM and never needs an API key. The real app has no
fake results anywhere: without a configured model it returns HTTP 503.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.llm.base import ImageInput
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
        {"name": "Dal", "portion": "1 bowl", "note": "", "calories": 200, "protein": 12}
    ],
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

    async def complete(
        self, system: str, user: str, image: Optional[ImageInput] = None
    ) -> str:
        self.calls.append(user)
        if "not valid JSON" in user:
            return json.dumps(PLATE_JSON)  # repair retry succeeds
        if "REPAIR-ME" in user and len(self.calls) == 1:
            return "this is not json"
        if "healthy meals" in user:
            return json.dumps(FRIDGE_JSON)
        return json.dumps(PLATE_JSON)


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
    assert body["provider"] == "openai_compatible"
    assert body["model"] == "fake-model"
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

    today = client.get("/api/today", params={"local_date": "2026-12-30"}).json()
    assert today["calories"] == 600
    assert today["protein"] == 25
    assert today["meals"] == 1
    assert today["goals"] == {"calories": 2000.0, "protein": 80.0}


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


def test_access_code_protects_api_but_not_health(tmp_path: Path):
    protected = make_client(tmp_path, app_access_code="my-secret-code")

    # Health stays open so the host can check the app is alive.
    assert protected.get("/api/health").status_code == 200
    # No code and wrong code are both refused.
    assert protected.get("/api/history").status_code == 401
    wrong = protected.get(
        "/api/history", headers={"X-App-Access-Code": "wrong-code"}
    )
    assert wrong.status_code == 401
    assert "access code" in wrong.json()["error"]
    # The right code works, also for AI calls.
    headers = {"X-App-Access-Code": "my-secret-code"}
    assert protected.get("/api/history", headers=headers).status_code == 200
    created = protected.post(
        "/api/analyze-plate", data={"description": "dal"}, headers=headers
    )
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
