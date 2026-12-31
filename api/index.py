"""Vercel entrypoint.

Vercel's Python runtime looks for a FastAPI instance named ``app`` in
``api/index.py``. The real app lives in ``backend/app/main.py``; this
file only makes the project root importable and re-exports it.

``vercel.json`` rewrites every ``/api/*`` request to this function and
bundles ``backend/**`` and ``public/**`` into it (``includeFiles``),
so the same FastAPI app serves the API and the frontend files.
The static files in ``public/`` are also served directly by Vercel.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make "backend.app..." importable when Vercel runs this file.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.main import app  # noqa: E402,F401  (Vercel needs this name)
