FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY public ./public

# SQLite database lives here; mount a volume to keep history.
RUN mkdir -p /app/data
ENV DATABASE_PATH=/app/data/plate.db
VOLUME ["/app/data"]

EXPOSE 8000
# Hosts like Render set PORT; local Docker falls back to 8000.
CMD ["sh", "-c", "uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
