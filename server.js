'use strict';

const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = __dirname;
const PUBLIC_DIR = path.join(ROOT, 'public');
const MAX_BODY_BYTES = 12 * 1024 * 1024;
const MODEL_TIMEOUT_MS = 120_000;

loadDotEnv(path.join(ROOT, '.env'));

const PORT = Number(process.env.PORT || 3000);
const HOST = process.env.HOST || '127.0.0.1';

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

function loadDotEnv(filePath) {
  let text;
  try {
    text = fs.readFileSync(filePath, 'utf8');
  } catch {
    return;
  }

  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    const equals = line.indexOf('=');
    if (equals < 1) continue;
    const key = line.slice(0, equals).trim();
    let value = line.slice(equals + 1).trim();
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1);
    }
    if (!(key in process.env)) process.env[key] = value;
  }
}

function sendJson(res, status, data) {
  const body = JSON.stringify(data);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(body),
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  res.end(body);
}

function sendError(res, status, message) {
  sendJson(res, status, { error: message });
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;

    req.on('data', (chunk) => {
      total += chunk.length;
      if (total > MAX_BODY_BYTES) {
        reject(Object.assign(new Error('The photo is too large. Please use a smaller photo.'), { status: 413 }));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      try {
        const text = Buffer.concat(chunks).toString('utf8');
        resolve(text ? JSON.parse(text) : {});
      } catch {
        reject(Object.assign(new Error('The app sent bad data. Please try again.'), { status: 400 }));
      }
    });
    req.on('error', reject);
  });
}

function cleanText(value, maxLength = 1000) {
  return typeof value === 'string' ? value.trim().slice(0, maxLength) : '';
}

function validImageDataUrl(value) {
  if (typeof value !== 'string' || !value) return '';
  if (!/^data:image\/(jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=\s]+$/.test(value)) {
    throw Object.assign(
      new Error('Please use a JPG, PNG, or WebP photo.'),
      { status: 400 },
    );
  }
  return value;
}

function modelConfig() {
  return {
    apiKey: cleanText(process.env.MODEL_API_KEY, 500),
    model: cleanText(process.env.MODEL_NAME, 200),
    baseUrl: cleanText(process.env.MODEL_BASE_URL, 500) || 'https://api.openai.com/v1',
  };
}

function chatCompletionsUrl(baseUrl) {
  const trimmed = baseUrl.replace(/\/+$/, '');
  return trimmed.endsWith('/chat/completions') ? trimmed : `${trimmed}/chat/completions`;
}

function extractJson(text) {
  const cleaned = String(text || '')
    .trim()
    .replace(/^```(?:json)?\s*/i, '')
    .replace(/\s*```$/, '');
  const start = cleaned.indexOf('{');
  const end = cleaned.lastIndexOf('}');
  if (start === -1 || end <= start) throw new Error('No JSON object in model reply');
  return JSON.parse(cleaned.slice(start, end + 1));
}

async function callModel({ systemPrompt, userPrompt, imageDataUrl }) {
  const { apiKey, model, baseUrl } = modelConfig();
  if (!apiKey || !model) {
    throw Object.assign(
      new Error(
        'The AI model is not set up yet. Add MODEL_API_KEY and MODEL_NAME in the server .env file, then restart the app.',
      ),
      { status: 503 },
    );
  }

  const userContent = [{ type: 'text', text: userPrompt }];
  if (imageDataUrl) {
    userContent.push({ type: 'image_url', image_url: { url: imageDataUrl } });
  }

  let response;
  try {
    response = await fetch(chatCompletionsUrl(baseUrl), {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${apiKey}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        model,
        temperature: 0.2,
        messages: [
          { role: 'system', content: systemPrompt },
          { role: 'user', content: userContent },
        ],
      }),
      signal: AbortSignal.timeout(MODEL_TIMEOUT_MS),
    });
  } catch {
    throw Object.assign(
      new Error('The AI model could not be reached. Please check the model settings and try again.'),
      { status: 502 },
    );
  }

  if (!response.ok) {
    // Do not send the provider response to the browser. It can contain
    // account or request details that the user does not need to see.
    throw Object.assign(
      new Error('The AI model could not answer. Please check MODEL_NAME, MODEL_BASE_URL, and your API key.'),
      { status: 502 },
    );
  }

  let payload;
  try {
    payload = await response.json();
  } catch {
    throw Object.assign(new Error('The AI model sent a bad answer. Please try again.'), { status: 502 });
  }

  const content = payload?.choices?.[0]?.message?.content;
  const text = Array.isArray(content)
    ? content.map((part) => part?.text || '').join('')
    : content;

  try {
    return extractJson(text);
  } catch {
    throw Object.assign(new Error('The AI model sent a bad answer. Please try again.'), { status: 502 });
  }
}

function number(value, fallback = 0) {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? Math.round(parsed * 10) / 10 : fallback;
}

function stringArray(value, limit) {
  if (!Array.isArray(value)) return [];
  return value.map((item) => cleanText(item, 300)).filter(Boolean).slice(0, limit);
}

function normalizePlateResult(raw) {
  if (!raw || typeof raw !== 'object') throw new Error('Bad plate result');

  const foods = Array.isArray(raw.foods)
    ? raw.foods.slice(0, 12).map((food) => ({
        name: cleanText(food?.name, 120),
        portion: cleanText(food?.portion, 120),
        calories: number(food?.calories),
        protein: number(food?.protein),
        note: cleanText(food?.note, 300),
      })).filter((food) => food.name)
    : [];

  const swaps = Array.isArray(raw.swaps)
    ? raw.swaps.slice(0, 4).map((swap) => ({
        instead: cleanText(swap?.instead, 160),
        tryThis: cleanText(swap?.tryThis, 160),
        why: cleanText(swap?.why, 300),
      })).filter((swap) => swap.instead && swap.tryThis)
    : [];

  const result = {
    isFood: raw.isFood !== false,
    title: cleanText(raw.title, 140) || 'Your plate',
    verdict: cleanText(raw.verdict, 300),
    score: Math.max(0, Math.min(100, Math.round(number(raw.score)))),
    calories: number(raw.calories),
    protein: number(raw.protein),
    carbs: number(raw.carbs),
    fat: number(raw.fat),
    fibre: number(raw.fibre),
    sugar: number(raw.sugar),
    foods,
    goodPoints: stringArray(raw.goodPoints, 5),
    tips: stringArray(raw.tips, 3),
    swaps,
  };

  if (result.isFood && (!result.foods.length || !result.verdict)) {
    throw new Error('Incomplete plate result');
  }
  return result;
}

function normalizeFridgeResult(raw) {
  if (!raw || typeof raw !== 'object') throw new Error('Bad fridge result');

  const meals = Array.isArray(raw.meals)
    ? raw.meals.slice(0, 3).map((meal) => ({
        name: cleanText(meal?.name, 140),
        whyGood: cleanText(meal?.whyGood, 300),
        timeMinutes: number(meal?.timeMinutes),
        calories: number(meal?.calories),
        protein: number(meal?.protein),
        ingredientsUsed: stringArray(meal?.ingredientsUsed, 12),
        steps: stringArray(meal?.steps, 8),
      })).filter((meal) => meal.name && meal.steps.length)
    : [];

  const result = {
    ingredientsFound: stringArray(raw.ingredientsFound, 30),
    meals,
    note: cleanText(raw.note, 300),
  };

  if (!result.meals.length) throw new Error('Incomplete fridge result');
  return result;
}

const SIMPLE_ENGLISH_RULES = [
  'Use very simple English.',
  'Use short, clear sentences.',
  'If you use a hard word, explain it in simple words.',
  'Nutrition numbers are estimates, not exact medical facts.',
  'Do not give medical advice or diagnose any health problem.',
  'Return only one valid JSON object. Do not use markdown.',
].join(' ');

async function analyzePlate(body) {
  const description = cleanText(body?.description, 1000);
  const imageDataUrl = validImageDataUrl(body?.imageDataUrl);
  if (!description && !imageDataUrl) {
    throw Object.assign(new Error('Please add a plate photo or write what you ate.'), { status: 400 });
  }

  const source = imageDataUrl
    ? 'Look at the plate photo and identify every food you can see.'
    : `The person ate this meal: "${description}".`;
  const extra = imageDataUrl && description
    ? ` The person also wrote: "${description}". Use this only as extra help.`
    : '';

  const raw = await callModel({
    systemPrompt: `You are a careful food and nutrition assistant. ${SIMPLE_ENGLISH_RULES}`,
    userPrompt: `${source}${extra}
Estimate the portion and nutrition for the full plate. If the photo does not show food, set isFood to false, use empty foods, and explain simply in verdict.
Return exactly this JSON shape:
{
  "isFood": true,
  "title": "short meal name",
  "verdict": "one simple sentence",
  "score": 0,
  "calories": 0,
  "protein": 0,
  "carbs": 0,
  "fat": 0,
  "fibre": 0,
  "sugar": 0,
  "foods": [{"name": "food", "portion": "estimated portion", "calories": 0, "protein": 0, "note": "short simple note"}],
  "goodPoints": ["good point"],
  "tips": ["action tip 1", "action tip 2", "action tip 3"],
  "swaps": [{"instead": "current choice", "tryThis": "healthier choice", "why": "simple reason"}]
}
Give exactly 3 tips when isFood is true. Give 2 swaps when a sensible swap exists.`,
    imageDataUrl,
  });

  try {
    return normalizePlateResult(raw);
  } catch {
    throw Object.assign(new Error('The AI model sent an incomplete answer. Please try again.'), { status: 502 });
  }
}

async function fridgeMeals(body) {
  const typed = Array.isArray(body?.ingredients)
    ? body.ingredients.map((item) => cleanText(item, 80)).filter(Boolean).slice(0, 40).join(', ')
    : cleanText(body?.ingredients, 1500);
  const imageDataUrl = validImageDataUrl(body?.imageDataUrl);
  if (!typed && !imageDataUrl) {
    throw Object.assign(new Error('Please add a fridge photo or write your ingredients.'), { status: 400 });
  }

  const source = imageDataUrl
    ? 'Look at the fridge or ingredients photo and identify the ingredients you can see.'
    : `The person has these ingredients: ${typed}.`;
  const extra = imageDataUrl && typed
    ? ` The person also wrote these ingredients: ${typed}.`
    : '';

  const raw = await callModel({
    systemPrompt: `You are a careful healthy cooking assistant. ${SIMPLE_ENGLISH_RULES}`,
    userPrompt: `${source}${extra}
Suggest exactly 3 healthy meals the person can make mainly from these ingredients. Common salt, oil, water, and basic spices may be assumed. Do not invent costly or hard-to-find ingredients. Keep steps easy for a home cook.
Return exactly this JSON shape:
{
  "ingredientsFound": ["ingredient"],
  "meals": [{
    "name": "meal name",
    "whyGood": "one simple sentence",
    "timeMinutes": 0,
    "calories": 0,
    "protein": 0,
    "ingredientsUsed": ["ingredient"],
    "steps": ["easy step 1", "easy step 2"]
  }],
  "note": "one short helpful note"
}`,
    imageDataUrl,
  });

  try {
    return normalizeFridgeResult(raw);
  } catch {
    throw Object.assign(new Error('The AI model sent an incomplete answer. Please try again.'), { status: 502 });
  }
}

function serveStatic(req, res, pathname) {
  const requested = pathname === '/' ? '/index.html' : pathname;
  let decoded;
  try {
    decoded = decodeURIComponent(requested);
  } catch {
    sendError(res, 400, 'Bad page address.');
    return;
  }

  const filePath = path.resolve(PUBLIC_DIR, `.${decoded}`);
  if (!filePath.startsWith(`${PUBLIC_DIR}${path.sep}`)) {
    sendError(res, 404, 'Page not found.');
    return;
  }

  fs.readFile(filePath, (error, data) => {
    if (error) {
      sendError(res, 404, 'Page not found.');
      return;
    }
    res.writeHead(200, {
      'Content-Type': MIME_TYPES[path.extname(filePath).toLowerCase()] || 'application/octet-stream',
      'Content-Length': data.length,
      'Cache-Control': 'no-cache',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
    });
    res.end(req.method === 'HEAD' ? undefined : data);
  });
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);

  try {
    if (url.pathname === '/api/health' && req.method === 'GET') {
      const { apiKey, model } = modelConfig();
      sendJson(res, 200, { ok: true, modelConfigured: Boolean(apiKey && model) });
      return;
    }

    if (url.pathname === '/api/analyze-plate' && req.method === 'POST') {
      sendJson(res, 200, await analyzePlate(await readJsonBody(req)));
      return;
    }

    if (url.pathname === '/api/fridge-meals' && req.method === 'POST') {
      sendJson(res, 200, await fridgeMeals(await readJsonBody(req)));
      return;
    }

    if (url.pathname.startsWith('/api/')) {
      sendError(res, 404, 'This app action was not found.');
      return;
    }

    if (req.method !== 'GET' && req.method !== 'HEAD') {
      sendError(res, 405, 'This action is not allowed.');
      return;
    }

    serveStatic(req, res, url.pathname);
  } catch (error) {
    sendError(res, error.status || 500, error.status ? error.message : 'Something went wrong. Please try again.');
  }
});

server.listen(PORT, HOST, () => {
  console.log(`Plate Nutrition App is running at http://${HOST}:${PORT}`);
});
