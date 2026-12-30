FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY public ./public

# Local Docker history lives here if you mount a volume and set
# DATABASE_PATH=/app/data/plate.db. On Google Cloud Run, do not use a
# file for history: set DATABASE_URL to Postgres (see README). Without
# DATABASE_URL on Cloud Run, the app uses temporary /tmp/plate.db.
RUN mkdir -p /app/data

EXPOSE 8000
# Hosts set PORT (Cloud Run uses 8080); local Docker falls back to 8000.
CMD ["sh", "-c", "uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
