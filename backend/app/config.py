"""App settings, read from environment variables / the .env file.

The LLM provider and model are chosen later by the owner, only through
.env (see .env.example). Nothing about the model is hard-coded in the app.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Load .env from the project root if it exists. Real environment variables
# (for example in Docker) always win over the file.
load_dotenv(PROJECT_ROOT / ".env", override=False)

# Friendly names the owner may write in .env -> internal provider name.
PROVIDER_ALIASES = {
    "openai_compatible": "openai_compatible",
    "openai-compatible": "openai_compatible",
    "openai": "openai_compatible",
    "openrouter": "openai_compatible",
    "groq": "openai_compatible",
    "together": "openai_compatible",
    "vllm": "openai_compatible",
    "ollama": "openai_compatible",
    "gemini": "gemini",
    "google": "gemini",
    "anthropic": "anthropic",
    "claude": "anthropic",
}

DEFAULT_BASE_URLS = {
    "openai_compatible": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com",
    "anthropic": "https://api.anthropic.com",
}


@dataclass
class Settings:
    """All runtime settings. The API key is never sent to the frontend."""

    llm_provider: str = ""
    llm_model: str = ""
    llm_api_key: str = ""
    llm_base_url: str = ""
    # Postgres URL for cloud hosting (Neon free). Empty = local SQLite file.
    database_url: str = ""
    # Safety limit: AI calls per hour from one internet address.
    ai_rate_limit_per_hour: int = 30
    db_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "plate.db")
    max_image_bytes: int = 8 * 1024 * 1024  # 8 MB
    # Speech-to-text model on Groq (env STT_MODEL can change it).
    stt_model: str = "whisper-large-v3-turbo"
    max_audio_bytes: int = 10 * 1024 * 1024  # 10 MB
    llm_timeout_seconds: float = 120.0

    @property
    def provider(self) -> str:
        """Normalised provider name, or '' if unknown / not set."""
        return PROVIDER_ALIASES.get(self.llm_provider.strip().lower(), "")

    @property
    def base_url(self) -> str:
        if self.llm_base_url.strip():
            return self.llm_base_url.strip().rstrip("/")
        return DEFAULT_BASE_URLS.get(self.provider, "")

    @property
    def is_configured(self) -> bool:
        """True only when provider, model and key are all present."""
        return bool(self.provider and self.llm_model.strip() and self.llm_api_key.strip())


def default_db_path() -> Path:
    """Where the SQLite file lives when DATABASE_URL is not set.

    On Google Cloud Run (it sets K_SERVICE) and on Vercel (it sets
    VERCEL) only /tmp is writable, and it is temporary: history there
    is lost when the app restarts and is not shared between copies.
    For real history on either host, set DATABASE_URL to Postgres
    (for example Neon free).
    """
    if os.getenv("K_SERVICE") or os.getenv("VERCEL"):
        return Path("/tmp/plate.db")
    return PROJECT_ROOT / "data" / "plate.db"


def load_settings() -> Settings:
    db_path = os.getenv("DATABASE_PATH", "").strip()
    return Settings(
        llm_provider=os.getenv("LLM_PROVIDER", ""),
        llm_model=os.getenv("LLM_MODEL", ""),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_base_url=os.getenv("LLM_BASE_URL", ""),
        database_url=os.getenv("DATABASE_URL", ""),
        stt_model=os.getenv("STT_MODEL", "").strip() or "whisper-large-v3-turbo",
        db_path=Path(db_path) if db_path else default_db_path(),
    )
