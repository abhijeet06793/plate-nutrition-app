# Plate Nutrition App 🥗

A real end-to-end app. Take a photo of your plate (or write what you ate)
and a multimodal LLM identifies the foods and returns nutrition details, a
health score, good points, simple action tips, and healthier swaps. Add a
fridge photo or ingredients and it suggests 3 healthy meals with easy steps.
Every result is saved in history, with today's calories/protein and goals.

**Backend: Python (FastAPI). Frontend: phone-first web UI in simple English.**
The LLM provider and model are **not** hard-coded — you choose them later
in `.env`. Until then the app runs, but AI calls return a clear
"model is not set up yet" error. There are no dummy or fake results anywhere.

## How it works

```
Phone / browser (public/)
  │  photo file + words  (multipart form)
  ▼
FastAPI backend (backend/app/main.py)
  │  validates image type/size, builds the prompt (prompts.py)
  ▼
LLM provider layer (backend/app/llm/)
  │  openai_compatible | gemini | anthropic   (chosen in .env)
  ▼
Multimodal LLM  ──►  JSON answer
  │
  ▼
Pydantic validation (schemas.py)  ── invalid? one repair retry, then error
  │
  ▼
History database (db.py)  ──►  structured result back to the phone
  Postgres if DATABASE_URL is set (cloud), else local SQLite file
```

## Folder map

```
backend/
  app/
    main.py          FastAPI app: API endpoints + serves the frontend
    config.py        Settings from .env (provider, model, key, base URL)
    schemas.py       Pydantic shapes the LLM answer must match
    prompts.py       System/user prompts (simple English, JSON only)
    services.py      Prompt -> LLM -> validated result (+1 repair retry)
    db.py            History + goals: Postgres (DATABASE_URL) or SQLite
    llm/
      base.py                Provider interface + error types
      openai_compatible.py   OpenAI / OpenRouter / Groq / Together / vLLM / Ollama
      gemini.py              Google Gemini
      anthropic.py           Anthropic Claude
      factory.py             Picks the provider from .env
  tests/
    test_api.py      API tests (fake provider exists ONLY in tests)
public/
  index.html         Screens: Scan Plate / Fridge / History
  styles.css         Phone-first styling
  app.js             Sends photo/words to the Python API, shows answers
requirements.txt     Python dependencies
Dockerfile           One-container run
cloudbuild.yaml      Google Cloud Build -> Cloud Run deploy
.env.example         Model config template (no secrets)
```

## Run it locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env: set LLM_PROVIDER, LLM_MODEL, LLM_API_KEY (see table below)

uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000 — on your phone, use your computer's local IP,
for example `http://192.168.1.10:8000`, on the same Wi-Fi.

Check the setup (never shows the key):

```bash
curl http://localhost:8000/api/health
# {"ok":true,"configured":true,"provider":"openai_compatible","model":"..."}
```

## Choose the model (.env)

| Provider (`LLM_PROVIDER`) | `LLM_BASE_URL` | Notes |
|---|---|---|
| `openai_compatible` | `https://api.openai.com/v1` | OpenAI. Also the default if left empty. |
| `openai_compatible` | `https://openrouter.ai/api/v1` | OpenRouter |
| `openai_compatible` | `https://api.groq.com/openai/v1` | Groq |
| `openai_compatible` | `https://api.together.xyz/v1` | Together |
| `openai_compatible` | `http://localhost:8000/v1` | Local vLLM |
| `openai_compatible` | `http://localhost:11434/v1` | Ollama (OpenAI-compatible endpoint) |
| `gemini` | *(empty = Google default)* | Google Gemini |
| `anthropic` | *(empty = Anthropic default)* | Anthropic Claude |

`LLM_MODEL` is the exact multimodal model name at that provider.
Chosen setup for this app: OpenRouter free router, `LLM_MODEL=openrouter/free`
(`LLM_PROVIDER=openai_compatible`,
`LLM_BASE_URL=https://openrouter.ai/api/v1`). The router picks a free
model that supports the request (image + text), so the exact model can
change from call to call. The earlier free Gemma 4 31B model
(`google/gemma-4-31b-it:free`) was busy on two live tests on
31 Dec 2026; after switching to the router, a live test succeeded.
Free OpenRouter models have a daily request limit, so a busy day can
still return a rate-limit error.
`LLM_API_KEY` stays on the server only — it is never sent to the browser.
For a local server with no key check, put any value, for example `local`.

## API

| Method | Path | What it does |
|---|---|---|
| GET | `/api/health` | App + model setup status (no key) |
| POST | `/api/analyze-plate` | Multipart: `image` file and/or `description`, optional `local_date` |
| POST | `/api/fridge-meals` | Multipart: `image` file and/or `ingredients`, optional `local_date` |
| GET | `/api/history` | Saved plate + fridge results, newest first |
| DELETE | `/api/history/{id}` | Delete one saved result |
| GET / PUT | `/api/goals` | Daily calorie + protein goals |
| GET | `/api/today?local_date=YYYY-MM-DD` | Today's totals vs goals |

Images: JPG, PNG or WebP, up to 8 MB. At least one of image/text is
required. If the model is not configured, AI endpoints return HTTP 503
with a simple-English setup message — never a fake answer.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest backend/tests -v
```

Tests use a fake provider that exists only inside the test file, so they
run with no API key and no network. They cover health (key never leaks),
plate analysis + history + today, image upload, fridge meals, goals,
delete, the JSON repair retry, validation errors, and the
missing-config 503, the access-code guard, and the AI rate limit.

## Docker

```bash
docker build -t plate-nutrition-app .
docker run --env-file .env -p 8000:8000 -v plate-data:/app/data plate-nutrition-app
```

## Host it on Vercel (chosen hosting, Hobby free)

Vercel runs the Python backend as a serverless function
(`api/index.py` exports the FastAPI app; `vercel.json` rewrites
`/api/*` to it and bundles `backend/**` + `public/**`). The frontend
in `public/` is served by Vercel, and the same FastAPI app also
serves it, so the phone only ever talks to one address.

Real limits to know:

- **Hobby is free for personal, non-commercial use only.** If this
  app ever makes money, it must move to Vercel Pro or another host.
- The function sleeps when nobody uses it and wakes on the next
  request (a few seconds). `maxDuration` is set to 180 seconds,
  inside the Hobby cap, so a slow AI photo scan can finish.
- Vercel accepts at most **4.5 MB per request**, so the frontend
  shrinks phone photos to 1600 px JPEG before upload.
- Vercel disk is temporary and not shared between copies. History
  must live in **Neon free Postgres** via `DATABASE_URL`. Without
  it, the app falls back to a temporary SQLite file in `/tmp` and
  history is lost when the app restarts.
- The per-address AI rate limit (30/hour) is kept in memory, so on
  Vercel it is a soft guard per running copy. The access code is
  the main protection for your LLM key.

### 1. Create the free Postgres database (Neon)

1. Create a free account at neon.tech and a new project.
   Pick a region close to India if offered.
2. Copy the connection string. It looks like
   `postgresql://user:password@host/dbname?sslmode=require`.
   This is your `DATABASE_URL`. Keep it secret.

### 2. Import the repo into Vercel and set environment variables

1. In Vercel, **Add New -> Project** and import this GitHub repo.
   Framework preset: **Other**. No build command is needed;
   Vercel installs Python packages from `requirements.txt`.
2. In **Project Settings -> Environment Variables**, add these for
   **Production** (and Preview if you use it). Never put real
   values in this repo or in chat:

| Variable | Value |
|---|---|
| `LLM_PROVIDER` | `openai_compatible` |
| `LLM_MODEL` | `openrouter/free` |
| `LLM_API_KEY` | Your OpenRouter API key |
| `LLM_BASE_URL` | `https://openrouter.ai/api/v1` |
| `DATABASE_URL` | Neon connection string from step 1 |
| `APP_ACCESS_CODE` | A long secret code only you know |

`APP_ACCESS_CODE` protects the public link: the app asks for the
code once on your phone, then remembers it there. Without it,
anyone who finds the link could use your LLM key.

3. Deploy. Then open `https://<your-project>.vercel.app/api/health`
   — it should show `"configured":true` with the provider and
   model names, and never the key.
4. On your iPhone, open the Vercel link in Safari, enter the
   access code once, then Share -> **Add to Home Screen**. It
   opens like a phone app.

Free OpenRouter models have a daily request limit, so a busy day
can return a rate-limit error from the model, separate from
Vercel's own free quota.

## Host it on Google Cloud Run (alternative, free quota)

Cloud Run runs the Docker container on Google's server and gives you a
public HTTPS link for your phone. With the settings below, personal use
can stay inside Cloud Run's free quota: the app **scales to zero**
(sleeps) when nobody uses it, so you are not paying for an always-on
server. The first open after sleep takes a few seconds to wake.

Cloud Run disk is temporary, so history must live outside it. That is
why this setup uses **Neon free Postgres** for history. Without
`DATABASE_URL`, the app falls back to a temporary SQLite file in `/tmp`
and history is lost when the app restarts.

### 1. Create the free Postgres database (Neon)

1. Create a free account at neon.tech and a new project.
   Pick a region close to India if offered.
2. Copy the connection string. It looks like
   `postgresql://user:password@host/dbname?sslmode=require`.
   This is your `DATABASE_URL`. Keep it secret.

### 2. Put secrets in Google Secret Manager

Never put secrets in this repo. In Google Cloud Console go to
**Security -> Secret Manager** and create these secrets:

| Secret | Value |
|---|---|
| `LLM_PROVIDER` | `openai_compatible`, `gemini`, or `anthropic` |
| `LLM_MODEL` | Exact multimodal model name at that provider |
| `LLM_API_KEY` | Your provider API key |
| `LLM_BASE_URL` | Provider address, or empty for the default |
| `DATABASE_URL` | Neon connection string from step 1 |
| `APP_ACCESS_CODE` | A long secret code only you know |

`APP_ACCESS_CODE` protects the public link: the app asks for the code
once on your phone, then remembers it there. Without it, anyone who
finds the link could use your LLM key. The backend also limits AI
calls to 30 per hour from one internet address.

### 3. Deploy

From the project folder, with the Google Cloud CLI (`gcloud`) signed in:

```bash
gcloud run deploy plate-nutrition-app \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated \
  --min-instances 0 \
  --max-instances 1 \
  --cpu 1 \
  --memory 512Mi \
  --concurrency 10 \
  --timeout 180 \
  --set-secrets LLM_PROVIDER=LLM_PROVIDER:latest,LLM_MODEL=LLM_MODEL:latest,LLM_API_KEY=LLM_API_KEY:latest,LLM_BASE_URL=LLM_BASE_URL:latest,DATABASE_URL=DATABASE_URL:latest,APP_ACCESS_CODE=APP_ACCESS_CODE:latest
```

What the settings mean:

- `--region asia-south1` — Mumbai region, close to India.
- `--allow-unauthenticated` — anyone can open the link; the app access
  code is what protects the API and your LLM key.
- `--min-instances 0` — scale to zero when idle. This is what keeps
  personal use inside the free quota. First request after sleep is
  slower while the container wakes.
- `--max-instances 1` — never run more than one copy, so cost and the
  in-memory rate limit stay predictable.
- `--cpu 1 --memory 512Mi --concurrency 10` — small size, enough for
  one person; up to 10 requests at the same time.
- `--timeout 180` — an AI photo scan may take time; allow 3 minutes.
- Billing is request-based by default: you pay only while a request is
  running, not while the app sleeps.

You can also set the same values as plain environment variables on the
Cloud Run service instead of Secret Manager, but Secret Manager is the
safer home for the API key, database URL, and access code.

For continuous deploy from GitHub, `cloudbuild.yaml` in this repo
builds the Dockerfile and deploys with the same settings. Create a
Cloud Build trigger on this repo and point it at that file. Secrets
already set on the service are kept.

### 4. Stay inside the free quota

- Cloud Run has a monthly free quota (requests, CPU-seconds, and
  memory-seconds). One person's daily scans should fit inside it, but
  it is a quota, not a promise: heavy use or abuse can go past it.
- Set a **budget alert** in Google Cloud Billing (for example ₹100)
  so you get an email early. Important: a budget alert only warns
  you — it is **not a hard cap** and does not stop billing by itself.
  `--max-instances 1` and the access code are your real cost guards.
- The LLM provider charges separately per scan, unless you pick a
  model with a free quota. Free hosting does not make the model free.

### 5. Use it on your iPhone

Open the Cloud Run HTTPS link in Safari, enter the access code once,
then Share -> **Add to Home Screen**. It opens like a phone app.

## Notes

- Nutrition numbers from a photo or words are a close guess from the
  model, not a medical report.
- History and goals are saved in Postgres when `DATABASE_URL` is set,
  else in a local SQLite file (`data/plate.db` by default).
  Photos are stored with their scan so History can show thumbnails.
- The Muse space version of this app uses Muse's built-in model. This
  GitHub copy is the standalone end-to-end app: Python backend + the
  provider/model you configure in `.env`.
