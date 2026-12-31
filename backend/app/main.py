"""FastAPI app: JSON API + the phone-first frontend, served together.

Run from the project root:
    uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
Then open http://localhost:8000
"""

from __future__ import annotations

import base64
import json
import re
import time
from collections import defaultdict, deque
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import db, services, stt
from .config import PROJECT_ROOT, Settings, load_settings
from .llm import ImageInput, LLMError, LLMNotConfigured, LLMProvider, get_provider
from .schemas import (
    AteMealRequest,
    ConsumptionRequest,
    DashboardSummary,
    Goals,
    HealthResponse,
    HistoryItem,
    PredictionRequest,
    SavedFridgeResult,
    SavedPlateResult,
    TodaySummary,
    TranscribeResponse,
)

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
# Audio the phone browser can record. iPhone Safari records MP4/M4A,
# Chrome records WebM. Extension -> content type sent to the voice service.
ALLOWED_AUDIO_TYPES = {
    "webm": "audio/webm",
    "mp4": "audio/mp4",
    "m4a": "audio/mp4",
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "mpeg": "audio/mpeg",
    "mpga": "audio/mpeg",
    "ogg": "audio/ogg",
    "flac": "audio/flac",
}
PUBLIC_DIR = PROJECT_ROOT / "public"


def create_app(
    settings: Optional[Settings] = None,
    provider: Optional[LLMProvider] = None,
    transcriber=None,
) -> FastAPI:
    """Build the app. Tests pass their own settings/provider here."""
    settings = settings or load_settings()
    # Postgres when DATABASE_URL is set (cloud), SQLite file otherwise.
    store = db.Database(settings.db_path, settings.database_url)
    store.init()

    app = FastAPI(title="Plate Nutrition App", version="1.0.0")
    app.state.settings = settings
    app.state.provider_override = provider
    app.state.transcriber_override = transcriber

    # Same-origin in normal use; CORS open so a future native app can call it.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------- public safety
    # Rate limit: at most ai_rate_limit_per_hour AI calls per hour from
    # one internet address. Kept in memory, so it is per running copy:
    # exact on Cloud Run (1 instance), a soft guard on Vercel.
    ai_call_times: dict[str, deque] = defaultdict(deque)
    AI_PATHS = {
        "/api/analyze-plate", "/api/analyze-plate/stream",
        "/api/fridge-meals", "/api/fridge-meals/stream",
        "/api/transcribe",
    }
    # Retry also calls the AI: /api/history/{id}/retry
    def is_ai_path(path: str) -> bool:
        return path in AI_PATHS or (
            path.startswith("/api/history/")
            and (path.endswith("/retry") or path.endswith("/retry/stream"))
        )

    def client_ip(request: Request) -> str:
        # Cloud Run and Vercel put the real visitor address first here.
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    @app.middleware("http")
    async def guard_public_url(request: Request, call_next):
        path = request.url.path
        if request.method != "OPTIONS" and path.startswith("/api/"):
            if request.method == "POST" and is_ai_path(path):
                now = time.monotonic()
                times = ai_call_times[client_ip(request)]
                while times and now - times[0] > 3600:
                    times.popleft()
                if len(times) >= settings.ai_rate_limit_per_hour:
                    return JSONResponse(
                        status_code=429,
                        content={
                            "error": "Too many AI scans in one hour. "
                            "Please wait some time and try again."
                        },
                    )
                times.append(now)
        return await call_next(request)

    @app.exception_handler(LLMNotConfigured)
    async def not_configured_handler(_: Request, exc: LLMNotConfigured):
        return JSONResponse(status_code=503, content={"error": str(exc)})

    @app.exception_handler(LLMError)
    async def llm_error_handler(_: Request, exc: LLMError):
        return JSONResponse(
            status_code=exc.status_code, content={"error": exc.message}
        )

    def resolve_provider() -> LLMProvider:
        if app.state.provider_override is not None:
            return app.state.provider_override
        return get_provider(settings)  # raises LLMNotConfigured -> 503

    async def read_image(upload: Optional[UploadFile]) -> Optional[ImageInput]:
        if upload is None or not upload.filename:
            return None
        if upload.content_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(
                status_code=422,
                detail="Please use a JPG, PNG, or WebP photo.",
            )
        data = await upload.read()
        if not data:
            raise HTTPException(status_code=422, detail="This photo is empty.")
        if len(data) > settings.max_image_bytes:
            raise HTTPException(
                status_code=422,
                detail="This photo is too big. Please use a photo under 8 MB.",
            )
        return ImageInput(data=data, mime_type=upload.content_type)

    async def read_images(
        single: Optional[UploadFile],
        multiple: Optional[list[UploadFile]],
        max_count: int = 3,
    ) -> list[ImageInput]:
        """Fridge photos: old single 'image' plus new 'images' list, max 3."""
        uploads = [u for u in [single, *(multiple or [])] if u and u.filename]
        if len(uploads) > max_count:
            raise HTTPException(
                status_code=422,
                detail="Please add at most 3 fridge photos.",
            )
        result: list[ImageInput] = []
        for upload in uploads:
            item = await read_image(upload)
            if item is not None:
                result.append(item)
        return result

    def clean_local_date(value: Optional[str]) -> str:
        if value:
            try:
                return date.fromisoformat(value).isoformat()
            except ValueError:
                raise HTTPException(
                    status_code=422, detail="local_date must look like 2026-12-30."
                )
        return date.today().isoformat()

    def image_from_data_url(data_url: Optional[str]) -> Optional[ImageInput]:
        """Turn a saved photo back into an image for Retry."""
        if not data_url or not data_url.startswith("data:"):
            return None
        try:
            header, encoded = data_url.split(",", 1)
            mime_type = header[5:].split(";")[0] or "image/jpeg"
            return ImageInput(
                data=base64.b64decode(encoded), mime_type=mime_type
            )
        except (ValueError, TypeError):
            return None


    # ------------------------------------------------------------ streaming
    # SSE: the phone sees live progress while the model writes, then one
    # final validated + saved result. A half answer is never saved.
    def sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data)}\n\n"

    def partial_fields(raw: str) -> dict:
        """Pull finished title/verdict text out of partial JSON, safely."""
        found = {}
        for key in ("title", "verdict"):
            match = re.search(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"', raw)
            if match:
                try:
                    found[key] = json.loads(f'"{match.group(1)}"')
                except ValueError:
                    pass
        return found

    async def stream_events(events, save_result):
        yield sse("status", {"message": "AI is looking at your food…"})
        last_sent = -1
        try:
            async for kind, payload in events:
                if kind == "progress":
                    raw = str(payload)
                    # Send progress when new readable text appears or
                    # the answer grew a good chunk (not every token).
                    fields = partial_fields(raw)
                    if len(raw) - last_sent >= 60 or fields:
                        last_sent = len(raw)
                        step = ("Looking at your food…" if len(raw) < 300
                                else "Checking quantity…" if len(raw) < 900
                                else "Writing simple tips…")
                        yield sse("progress", {"message": step, **fields})
                elif kind == "result":
                    saved = save_result(payload)
                    yield sse("result", saved.model_dump())
        except (LLMError, LLMNotConfigured) as exc:
            message = exc.message if isinstance(exc, LLMError) else str(exc)
            yield sse("error", {"error": message})

    def streaming_response(events, save_result) -> StreamingResponse:
        return StreamingResponse(
            stream_events(events, save_result),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def save_plate(result, image_input, text, fix, day) -> SavedPlateResult:
        scan_id, created_at = store.insert_scan(
            kind="plate", local_date=day, title=result.title,
            calories=result.calories if result.isFood else 0,
            protein=result.protein if result.isFood else 0,
            score=result.score,
            image_data_url=image_input.data_url if image_input else None,
            result={**result.model_dump(), 'predictionConfirmed': False}, description=text, correction=fix,
        )
        return SavedPlateResult(
            **{**result.model_dump(), 'predictionConfirmed': False}, id=scan_id, localDate=day,
            createdAt=created_at, consumed=None,
        )

    def save_fridge(result, image_inputs, day, text=None, fix=None) -> SavedFridgeResult:
        # History thumbnail: first fridge photo (combined result saved).
        first = image_inputs[0] if image_inputs else None
        scan_id, created_at = store.insert_scan(
            kind="fridge", local_date=day, title="Fridge meal ideas",
            calories=0, protein=0, score=None,
            image_data_url=first.data_url if first else None,
            result=result.model_dump(), description=text, correction=fix,
        )
        return SavedFridgeResult(
            **result.model_dump(), id=scan_id, localDate=day,
            createdAt=created_at,
        )

    # ------------------------------------------------------------------ API

    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        # Only readiness is public. Provider/model/key stay private.
        return HealthResponse(
            configured=settings.is_configured
            or app.state.provider_override is not None,
        )

    @app.post("/api/analyze-plate", response_model=SavedPlateResult)
    async def analyze_plate(
        image: Optional[UploadFile] = File(default=None),
        description: Optional[str] = Form(default=None),
        correction: Optional[str] = Form(default=None),
        local_date: Optional[str] = Form(default=None),
    ) -> SavedPlateResult:
        image_input = await read_image(image)
        text = (description or "").strip() or None
        fix = (correction or "").strip() or None
        if image_input is None and text is None and fix is None:
            raise HTTPException(
                status_code=422,
                detail="Please add a plate photo or write what you ate.",
            )
        result = await services.analyze_plate(
            resolve_provider(), text, image_input, correction=fix
        )
        day = clean_local_date(local_date)
        return save_plate(result, image_input, text, fix, day)



    @app.post("/api/analyze-plate/stream")
    async def analyze_plate_stream(
        image: Optional[UploadFile] = File(default=None),
        description: Optional[str] = Form(default=None),
        correction: Optional[str] = Form(default=None),
        local_date: Optional[str] = Form(default=None),
    ):
        image_input = await read_image(image)
        text = (description or "").strip() or None
        fix = (correction or "").strip() or None
        if image_input is None and text is None and fix is None:
            raise HTTPException(
                status_code=422,
                detail="Please add a plate photo or write what you ate.",
            )
        day = clean_local_date(local_date)
        provider = resolve_provider()
        return streaming_response(
            services.analyze_plate_stream(provider, text, image_input, correction=fix),
            lambda result: save_plate(result, image_input, text, fix, day),
        )

    @app.post("/api/transcribe", response_model=TranscribeResponse)
    async def transcribe(audio: UploadFile = File(...)) -> TranscribeResponse:
        """Speech to text: phone recording -> voice service -> text.

        The frontend puts the text in the typing box; the user checks
        it before it goes to the LLM, so nothing is auto-submitted.
        """
        filename = (audio.filename or "voice.webm").strip()
        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        content_type = ALLOWED_AUDIO_TYPES.get(extension)
        if content_type is None:
            raise HTTPException(
                status_code=422,
                detail="Please record your voice in the app, or type instead.",
            )
        data = await audio.read()
        if not data:
            raise HTTPException(
                status_code=422,
                detail="We could not hear any words. Please try again, or type instead.",
            )
        if len(data) > settings.max_audio_bytes:
            raise HTTPException(
                status_code=422,
                detail="This recording is too long. Please speak for a shorter time.",
            )
        if app.state.transcriber_override is not None:
            text = await app.state.transcriber_override(
                data, filename, content_type
            )
        else:
            text = await stt.transcribe_audio(
                settings, data, filename, content_type
            )
        return TranscribeResponse(text=text)

    @app.post("/api/fridge-meals", response_model=SavedFridgeResult)
    async def fridge_meals(
        image: Optional[UploadFile] = File(default=None),
        images: list[UploadFile] = File(default=[]),
        ingredients: Optional[str] = Form(default=None),
        local_date: Optional[str] = Form(default=None),
    ) -> SavedFridgeResult:
        image_inputs = await read_images(image, images, max_count=3)
        text = (ingredients or "").strip() or None
        if not image_inputs and text is None:
            raise HTTPException(
                status_code=422,
                detail="Please add fridge photos, write, or speak your ingredients.",
            )
        result = await services.fridge_meals(
            resolve_provider(), text, images=image_inputs
        )
        day = clean_local_date(local_date)
        return save_fridge(result, image_inputs, day, text)


    @app.post("/api/fridge-meals/stream")
    async def fridge_meals_stream(
        image: Optional[UploadFile] = File(default=None),
        images: list[UploadFile] = File(default=[]),
        ingredients: Optional[str] = Form(default=None),
        local_date: Optional[str] = Form(default=None),
    ):
        image_inputs = await read_images(image, images, max_count=3)
        text = (ingredients or "").strip() or None
        if not image_inputs and text is None:
            raise HTTPException(
                status_code=422,
                detail="Please add fridge photos, write, or speak your ingredients.",
            )
        day = clean_local_date(local_date)
        provider = resolve_provider()
        return streaming_response(
            services.fridge_meals_stream(provider, text, images=image_inputs),
            lambda result: save_fridge(result, image_inputs, day, text),
        )

    @app.get("/api/history", response_model=list[HistoryItem])
    async def history(limit: int = Query(default=100, ge=1, le=500)):
        return store.list_history(limit=limit)

    @app.post("/api/history/{scan_id}/consumption", response_model=HistoryItem)
    async def set_consumption(scan_id: int, body: ConsumptionRequest):
        scan = store.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="This scan was not found.")
        if scan["kind"] != "plate":
            raise HTTPException(
                status_code=422,
                detail="Only plate scans can be marked as eaten.",
            )
        return store.set_consumption(scan_id, body.consumed)

    @app.post("/api/history/{scan_id}/prediction", response_model=HistoryItem)
    async def set_prediction(scan_id: int, body: PredictionRequest):
        scan = store.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="This scan was not found.")
        if scan["kind"] != "plate":
            raise HTTPException(status_code=422, detail="Only plate scans can be confirmed.")
        return store.set_prediction(scan_id, body.confirmed)

    @app.post("/api/history/{scan_id}/ate-meal", response_model=SavedPlateResult)
    async def ate_fridge_meal(scan_id: int, body: AteMealRequest):
        """Log a fridge meal idea as eaten, so it counts in Dashboard."""
        scan = store.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="This scan was not found.")
        if scan["kind"] != "fridge":
            raise HTTPException(status_code=422, detail="Only fridge meals can be logged this way.")
        meals = scan["result"].get("meals") or []
        if body.mealIndex >= len(meals):
            raise HTTPException(status_code=422, detail="This meal was not found.")
        meal = meals[body.mealIndex]
        day = clean_local_date(body.localDate)
        result = {
            "isFood": True, "title": meal.get("name", "Fridge meal"),
            "verdict": "Cooked from your fridge meal idea. Only calories and protein were estimated for this meal.",
            "score": 0, "calories": meal.get("calories", 0),
            "protein": meal.get("protein", 0), "carbs": 0, "fat": 0,
            "fibre": 0, "sugar": 0,
            "foods": [{"name": meal.get("name", "Meal"), "portion": "1 serving",
                       "note": "From fridge meal idea",
                       "calories": meal.get("calories", 0),
                       "protein": meal.get("protein", 0)}],
            "quantityAnalysis": None,
            "goodPoints": [meal["whyGood"]] if meal.get("whyGood") else [],
            "tips": [], "swaps": [], "predictionConfirmed": True,
        }
        new_id, created_at = store.insert_scan(
            kind="plate", local_date=day, title=result["title"],
            calories=result["calories"], protein=result["protein"], score=None,
            image_data_url=scan.get("imageDataUrl"), result=result,
            consumed=True, description="Fridge meal: " + result["title"],
        )
        return SavedPlateResult(**result, id=new_id, localDate=day,
                                createdAt=created_at, consumed=True)

    async def _retry_inputs(scan, image, images, description, correction):
        text = (description or "").strip() or scan.get("description")
        fix = (correction or "").strip() or None
        if scan["kind"] == "fridge":
            image_inputs = await read_images(image, images, max_count=3)
            if not image_inputs:
                saved = image_from_data_url(scan.get("imageDataUrl"))
                image_inputs = [saved] if saved else []
            if not image_inputs and not text and not fix:
                raise HTTPException(status_code=422, detail="This old fridge scan has no photo or ingredients saved. Please add fridge photos again.")
            return image_inputs, text, fix
        image_input = await read_image(image) or image_from_data_url(scan.get("imageDataUrl"))
        if image_input is None and not text and not fix:
            raise HTTPException(status_code=422, detail="This old scan has no photo or words saved. Please scan the plate again.")
        return image_input, text, fix

    def _save_retry(scan, result, image_input, text, fix):
        scan_id = scan["id"]
        if scan["kind"] == "fridge":
            first = image_input[0] if image_input else None
            updated = store.update_scan(
                scan_id, title="Fridge meal ideas", calories=0, protein=0,
                score=None, result=result.model_dump(),
                image_data_url=first.data_url if first else None,
                description=text, correction=fix)
            return SavedFridgeResult(**result.model_dump(), id=scan_id,
                localDate=updated["localDate"], createdAt=updated["createdAt"])
        data = {**result.model_dump(), "predictionConfirmed": False}
        updated = store.update_scan(
            scan_id, title=result.title,
            calories=result.calories if result.isFood else 0,
            protein=result.protein if result.isFood else 0,
            score=result.score, result=data,
            image_data_url=image_input.data_url if image_input else None,
            description=text, correction=fix)
        return SavedPlateResult(**data, id=scan_id,
            localDate=updated["localDate"], createdAt=updated["createdAt"],
            consumed=updated["consumed"])

    @app.post("/api/history/{scan_id}/retry")
    async def retry_scan(
        scan_id: int,
        image: Optional[UploadFile] = File(default=None),
        images: list[UploadFile] = File(default=[]),
        description: Optional[str] = Form(default=None),
        correction: Optional[str] = Form(default=None),
    ):
        """Re-run a plate or fridge scan when the prediction looks wrong."""
        scan = store.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="This scan was not found.")
        image_input, text, fix = await _retry_inputs(scan, image, images, description, correction)
        if scan["kind"] == "fridge":
            result = await services.fridge_meals(resolve_provider(), text, images=image_input, correction=fix)
        else:
            result = await services.analyze_plate(resolve_provider(), text, image_input, correction=fix)
        return _save_retry(scan, result, image_input, text, fix)

    @app.post("/api/history/{scan_id}/retry/stream")
    async def retry_scan_stream(
        scan_id: int,
        image: Optional[UploadFile] = File(default=None),
        images: list[UploadFile] = File(default=[]),
        description: Optional[str] = Form(default=None),
        correction: Optional[str] = Form(default=None),
    ):
        scan = store.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="This scan was not found.")
        image_input, text, fix = await _retry_inputs(scan, image, images, description, correction)
        provider = resolve_provider()
        if scan["kind"] == "fridge":
            events = services.fridge_meals_stream(provider, text, images=image_input, correction=fix)
        else:
            events = services.analyze_plate_stream(provider, text, image_input, correction=fix)
        return streaming_response(events, lambda result: _save_retry(scan, result, image_input, text, fix))

    @app.get("/api/dashboard", response_model=DashboardSummary)
    async def dashboard(local_date: Optional[str] = Query(default=None)):
        day = clean_local_date(local_date)
        data = store.dashboard(day)
        goals = Goals(**store.get_goals())
        data["caloriesLeft"] = max(0.0, goals.calories - data["today"]["calories"])
        return DashboardSummary(**data, goals=goals)

    @app.delete("/api/history/{scan_id}")
    async def delete_history(scan_id: int):
        if not store.delete_scan(scan_id):
            raise HTTPException(status_code=404, detail="This scan was not found.")
        return {"ok": True, "deleted": scan_id}

    @app.get("/api/goals", response_model=Goals)
    async def get_goals() -> Goals:
        return Goals(**store.get_goals())

    @app.put("/api/goals", response_model=Goals)
    async def put_goals(goals: Goals) -> Goals:
        return Goals(**store.save_goals(goals.calories, goals.protein))

    @app.get("/api/today", response_model=TodaySummary)
    async def today(local_date: Optional[str] = Query(default=None)):
        day = clean_local_date(local_date)
        totals = store.today_totals(day)
        return TodaySummary(
            localDate=day,
            calories=totals["calories"],
            protein=totals["protein"],
            meals=totals["meals"],
            goals=Goals(**store.get_goals()),
        )

    # ------------------------------------------------------------- Frontend
    # Mounted last, so /api/* routes above always win.
    if PUBLIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=PUBLIC_DIR, html=True), name="frontend")

    return app


app = create_app()
