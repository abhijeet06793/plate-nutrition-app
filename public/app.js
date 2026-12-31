'use strict';

/*
  Plate Nutrition App - frontend (the part you see on the phone).

  This file only does 3 jobs:
  1. Show the screens (Scan Plate / Fridge / History).
  2. Send the photo or words to the Python backend (/api/...).
  3. Show the answer that comes back.

  All real work (AI model call, saving history, goals) happens in the
  Python backend.
*/

const COMMON_INGREDIENTS = [
  'Eggs', 'Paneer', 'Chicken', 'Dal', 'Rice', 'Roti', 'Spinach', 'Tomato',
  'Onion', 'Potato', 'Carrot', 'Peas', 'Curd', 'Milk', 'Oats', 'Beans',
];

// Files the user picked, waiting to be sent to the backend.
const state = {
  plateFile: null,
  fridgeFiles: [], // up to 3 fridge photos, checked together
  selectedIngredients: new Set(),
  // Last scan in this session, so Retry can resend the original photo.
  lastPlateId: null,
  lastPlateFile: null,
  lastPlateDescription: '',
  goals: { calories: 2000, protein: 80 },
  lastFridgeId: null,
};

const MAX_FRIDGE_PHOTOS = 3;
const $ = (selector) => document.querySelector(selector);

// If any script error happens in a phone webview, show it plainly
// instead of leaving buttons silently dead.
function showAppError() {
  if (document.getElementById('app-error')) return;
  const box = document.createElement('div');
  box.id = 'app-error';
  box.className = 'app-error';
  box.innerHTML = '<strong>Something went wrong in the app.</strong> '
    + '<button type="button" onclick="location.reload()">Reload app</button>';
  document.body.prepend(box);
}
window.addEventListener('error', showAppError);
window.addEventListener('unhandledrejection', showAppError);

// ---------------------------------------------------------------- helpers

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

function formatNumber(value) {
  const number = Number(value) || 0;
  return Number.isInteger(number) ? String(number) : number.toFixed(1);
}

// Today's date on this phone, like "2026-12-30". Sent to the backend so
// "Today" totals use the user's day, not the server's day.
function localDateKey(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function setStatus(selector, message, isError = false) {
  const element = $(selector);
  element.textContent = message;
  element.classList.toggle('error', isError);
}

// Clear old printed result and show loading, so retry feels like a
// fresh page: old answer goes off, new answer comes in its place.
function showLoading(container, message) {
  if (!container) return;
  container.innerHTML = `<article class="result-card loading-card" role="status" aria-live="polite"><div class="spinner" aria-hidden="true"></div><p>${escapeHtml(message)}</p><p class="stream-live" aria-live="polite"></p></article>`;
  container.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// One place that talks to the Python backend and turns errors into
// simple-English messages for the user.
async function api(path, options = {}) {
  const { timeoutMs = (options.method && options.method !== 'GET' ? 180000 : 15000), ...fetchOptions } = options;
  const controller = typeof AbortController !== 'undefined'
    ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  let response;
  try {
    response = await fetch(path,
      controller ? { ...fetchOptions, signal: controller.signal } : fetchOptions);
  } catch (error) {
    if (error.name === 'AbortError') {
      throw new Error('This is taking too long. Check your internet and tap Try again.');
    }
    throw new Error('Could not reach the app server. Check your internet and tap Try again.');
  } finally {
    if (timer) clearTimeout(timer);
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    let message = payload.error || payload.detail || 'Something went wrong. Please try again.';
    if (Array.isArray(message)) message = message[0]?.msg || 'Please check your input and try again.';
    throw new Error(message);
  }
  return payload;
}

// Streaming call: server sends live progress (SSE) while the AI
// writes, then one final saved result. Words appear on screen as
// they come, like typing. Falls back to the normal call if the
// stream cannot start.
async function apiStream(path, form, container, fallbackPath) {
  const live = () => container?.querySelector('.stream-live');
  const canStream = typeof ReadableStream !== 'undefined'
    && typeof TextDecoder !== 'undefined'
    && typeof AbortController !== 'undefined';
  if (!canStream) return api(fallbackPath, { method: 'POST', body: form });

  const controller = new AbortController();
  let firstEventSeen = false;
  let timedOutWaiting = false;
  // If no first stream event in 12 seconds, stop streaming and use
  // the normal endpoint. The server sends a status event first,
  // before calling the AI, so no result has been saved yet.
  const firstTimer = setTimeout(() => {
    if (!firstEventSeen) { timedOutWaiting = true; controller.abort(); }
  }, 12000);
  const overallTimer = setTimeout(() => controller.abort(), 180000);
  let response;
  try {
    response = await fetch(path,
      { method: 'POST', body: form, signal: controller.signal });
  } catch (error) {
    clearTimeout(firstTimer); clearTimeout(overallTimer);
    if (timedOutWaiting || !firstEventSeen) {
      if (live()) live().textContent = 'Still working…';
      return api(fallbackPath, { method: 'POST', body: form });
    }
    throw new Error('Could not reach the app server. Check your internet and tap Try again.');
  }
  if (!response.ok || !response.body
      || typeof response.body.getReader !== 'function') {
    clearTimeout(firstTimer); clearTimeout(overallTimer);
    if (!response.ok && response.status !== 404 && response.status !== 405) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.error || payload.detail ||
        'Something went wrong. Please try again.');
    }
    return api(fallbackPath, { method: 'POST', body: form });
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let result = null;
  let streamError = null;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!firstEventSeen) {
        firstEventSeen = true;
        clearTimeout(firstTimer);
      }
      buffer += decoder.decode(value, { stream: true });
      let split;
      while ((split = buffer.indexOf('\n\n')) >= 0) {
        const block = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        const event = block.match(/^event: (.+)$/m)?.[1];
        const dataLine = block.match(/^data: (.+)$/m)?.[1];
        if (!event || !dataLine) continue;
        let data;
        try { data = JSON.parse(dataLine); } catch { continue; }
        if ((event === 'progress' || event === 'status') && live()) {
          const words = [data.title, data.verdict].filter(Boolean).join(' — ');
          live().textContent = words
            ? `${words} …`
            : (data.message || 'Looking at your food…');
        } else if (event === 'result') {
          result = data;
        } else if (event === 'error') {
          streamError = data.error;
        }
      }
    }
  } catch (error) {
    clearTimeout(firstTimer); clearTimeout(overallTimer);
    if (timedOutWaiting && !result) {
      if (live()) live().textContent = 'Still working…';
      return api(fallbackPath, { method: 'POST', body: form });
    }
    if (!result) {
      throw new Error(error.name === 'AbortError'
        ? 'This is taking too long. Check your internet and tap Try again.'
        : 'The connection stopped in between. Please tap Try again.');
    }
  }
  clearTimeout(firstTimer); clearTimeout(overallTimer);
  if (streamError) throw new Error(streamError);
  if (!result) {
    // Stream ended with no result and no error: use normal endpoint.
    return api(fallbackPath, { method: 'POST', body: form });
  }
  return result;
}

// ------------------------------------------------------------- photo input

// Shrink a big phone photo before upload. Vercel accepts at most
// 4.5 MB per request, and a smaller photo also uploads faster and
// costs fewer model tokens. 1280 px is plenty to see the food.
async function shrinkPhoto(file, maxSide = 1280, quality = 0.8) {
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    if (scale === 1 && file.size <= 3.5 * 1024 * 1024) return file;
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) =>
      canvas.toBlob(resolve, 'image/jpeg', quality));
    if (!blob) return file;
    return new File([blob], 'photo.jpg', { type: 'image/jpeg' });
  } catch {
    return file; // If shrinking fails, send the original photo.
  }
}

function setupPhoto({ input, extraInputs = [], preview, label, removeButton, retakeButton, stateKey, status }) {
  const allInputs = [input, ...extraInputs.filter(Boolean)];
  allInputs.forEach((item) => item.addEventListener('change', async () => {
    const sourceInput = item;
    const file = sourceInput.files?.[0];
    if (!file) return;
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      sourceInput.value = '';
      setStatus(status, 'Please use a JPG, PNG, or WebP photo.', true);
      return;
    }
    if (file.size > 8 * 1024 * 1024) {
      sourceInput.value = '';
      setStatus(status, 'This photo is too big. Please use a photo under 8 MB.', true);
      return;
    }
    const ready = await shrinkPhoto(file);
    state[stateKey] = ready;
    preview.src = URL.createObjectURL(ready); // preview only, not saved here
    preview.hidden = false;
    label.hidden = true;
    removeButton.hidden = false;
    if (retakeButton) retakeButton.hidden = false;
    setStatus(status, 'Photo is ready.');
  }));

  function clearPhoto() {
    state[stateKey] = null;
    allInputs.forEach((item) => { item.value = ''; });
    preview.removeAttribute('src');
    preview.hidden = true;
    label.hidden = false;
    removeButton.hidden = true;
    if (retakeButton) retakeButton.hidden = true;
  }
  removeButton.addEventListener('click', () => {
    clearPhoto();
    setStatus(status, '');
  });
  // Retake: wrong photo? Clear it and open camera/photos again.
  retakeButton?.addEventListener('click', () => {
    clearPhoto();
    setStatus(status, 'Take a new photo.');
    input.click();
  });
}

// ---------------------------------------------------------- result display

function listHtml(items, ordered = false) {
  if (!items?.length) return '';
  const tag = ordered ? 'ol' : 'ul';
  return `<${tag}>${items.map((item) => `<li>${escapeHtml(item)}</li>`).join('')}</${tag}>`;
}

// Remove repeated points: same or almost-same text should show once,
// even if the AI wrote it in good points, tips and swaps.
function normalisePoint(text) {
  return String(text || '').toLowerCase().replace(/[^a-z0-9 ]/g, ' ')
    .split(/\s+/).filter((w) => w.length > 2 &&
      !['the','and','for','with','your','you','this','that','more','less'].includes(w));
}
function isRepeat(text, seen) {
  const words = new Set(normalisePoint(text));
  if (!words.size) return true;
  for (const other of seen) {
    const shared = [...words].filter((w) => other.has(w)).length;
    if (shared / Math.min(words.size, other.size) >= 0.75) return true;
  }
  seen.push(words);
  return false;
}
function dedupePoints(items, seen) {
  return (items || []).filter((item) => !isRepeat(item, seen));
}

function macroHtml(label, value, unit, goal) {
  if (!goal) {
    return `<div class="macro"><strong>${formatNumber(value)}${unit}</strong><span>${label}</span></div>`;
  }
  const width = Math.max(0, Math.min(100, ((Number(value) || 0) / goal) * 100));
  return `<div class="macro"><strong>${formatNumber(value)}${unit}</strong><span>${label} of ${formatNumber(goal)}${unit} daily goal</span><div class="bar"><span style="width:${width}%"></span></div></div>`;
}

function scoreLabel(score) {
  const value = Number(score) || 0;
  if (value >= 75) return 'Good';
  if (value >= 55) return 'Okay';
  return 'Needs balance';
}

function errorCardHtml(message, kind) {
  return `<article class="result-card error-card"><h2>Something went wrong</h2><p>${escapeHtml(message)}</p><p class="small">Your photo and words are still ready above.</p><button type="button" class="primary-button" data-error-retry="${escapeHtml(kind)}">Try again</button></article>`;
}

// ------------------------------------------------------ consumed or not
// After a scan we ask: are you eating this? Only "Yes, I ate it"
// food is counted in Today and the Dashboard.

function consumedBadge(consumed) {
  if (consumed === true) return '<span class="badge badge-ate">Consumed</span>';
  if (consumed === false) return '<span class="badge badge-not">Not consumed</span>';
  return '<span class="badge badge-pending">Not chosen</span>';
}

function consumptionHtml(result) {
  if (!result.id) return '';
  const chosen = result.consumed === true
    ? '<p class="consumed-note">Added to your dashboard.</p>'
    : result.consumed === false
      ? '<p class="consumed-note">Not added to your dashboard.</p>'
      : '';
  return `
    <div class="consumption-box" id="consumption-${escapeHtml(result.id)}">
      <h3>Did you eat it?</h3>
      <div class="consumption-buttons">
        <button type="button" class="eat-button ${result.consumed === true ? 'selected' : ''}" data-eat="${escapeHtml(result.id)}" data-consumed="true">Yes, I ate it</button>
        <button type="button" class="eat-button not ${result.consumed === false ? 'selected' : ''}" data-eat="${escapeHtml(result.id)}" data-consumed="false">No, not eating</button>
      </div>
      ${chosen}
    </div>`;
}

// Deep quantity analysis: how much of each food, how the AI estimated
// it, and the calories for that quantity.
function quantityHtml(result) {
  const analysis = result.quantityAnalysis;
  const foods = result.foods || [];
  const hasGrams = foods.some((food) => Number(food.quantityGrams) > 0);
  if (!analysis && !hasGrams) return ''; // old saved result
  const rows = foods.map((food) => `
    <tr>
      <td><strong>${escapeHtml(food.name)}</strong><br><span class="small">${escapeHtml(food.portion || '')}${food.note ? ` · ${escapeHtml(food.note)}` : ''}</span></td>
      <td>${Number(food.quantityGrams) > 0 ? `about ${formatNumber(food.quantityGrams)}g` : '—'}${food.quantityBasis ? `<br><span class="small">${escapeHtml(food.quantityBasis)}</span>` : ''}</td>
      <td class="quantity-cal">${formatNumber(food.calories)} cal<br><span class="small">${formatNumber(food.protein)}g protein</span></td>
    </tr>`).join('');
  const confidence = analysis?.confidence
    ? `<span class="badge badge-confidence">${escapeHtml(analysis.confidence)} confidence</span>`
    : '';
  const uncertain = analysis?.uncertainAbout?.length
    ? `<p class="small">Hard to know from the photo: ${analysis.uncertainAbout.map(escapeHtml).join('; ')}.</p>`
    : '';
  return `
    <div class="quantity-box">
      <h3>Quantity analysis ${confidence}</h3>
      ${analysis?.totalWeightGrams ? `<p>Total food: <strong>about ${formatNumber(analysis.totalWeightGrams)}g</strong></p>` : ''}
      <table class="quantity-table">
        <thead><tr><th>Food</th><th>Quantity</th><th>Calories</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
      ${uncertain}
    </div>`;
}

// Retry / Correct it: the AI can be wrong, so the user can scan again
// or type the correct food. The correction is trusted over the photo.
function retryHtml(result, context) {
  if (!result.id || !context) return '';
  const key = `${context}-${result.id}`;
  const confirmed = result.predictionConfirmed
    ? '<p class="predicted-ok">Great, food predicted correctly.</p>' : '';
  return `
    <div class="retry-box">
      <h3>Food predicted correctly?</h3>
      ${confirmed}
      <div class="retry-buttons three">
        ${result.predictionConfirmed ? '' : `<button type="button" class="retry-button yes" data-predicted-yes="${escapeHtml(key)}" data-scan-id="${escapeHtml(result.id)}">Yes, correct</button>`}
        <button type="button" class="retry-button" data-retry="${escapeHtml(result.id)}" data-context="${escapeHtml(context)}">Retry</button>
        <button type="button" class="retry-button correct" data-correct-toggle="${escapeHtml(key)}">Correct it</button>
      </div>
      <div class="correction-box" id="correction-${escapeHtml(key)}" hidden>
        <label class="field-label" for="correction-text-${escapeHtml(key)}">Type or speak the correct food</label>
        <textarea id="correction-text-${escapeHtml(key)}" rows="2" placeholder="Example: 2 roti, 1 bowl dal, no rice"></textarea>
        <div class="mic-row"><button type="button" class="mic-button" data-mic="correction-text-${escapeHtml(key)}" aria-label="Speak the correction instead of typing"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7" stroke-linecap="round"/></svg><span>Speak</span></button><span class="mic-hint">Tap Speak, talk, tap Stop. Words will come in the box.</span></div>
        <button type="button" class="primary-button correction-submit" data-correct-submit="${escapeHtml(result.id)}" data-context="${escapeHtml(context)}" data-key="${escapeHtml(key)}">Scan again with correction</button>
      </div>
      <p class="status retry-status" role="status" aria-live="polite"></p>
    </div>`;
}

function fridgeRetryHtml(result, context) {
  const fridgeId = result.id;
  if (!fridgeId || !context) return '';
  const key = `${context}-fridge-${fridgeId}`;
  return `
    <div class="retry-box">
      <h3>Ingredients wrong?</h3>
      <div class="retry-buttons">
        <button type="button" class="retry-button" data-retry="${escapeHtml(fridgeId)}" data-context="${escapeHtml(context)}" data-kind="fridge">Retry</button>
        <button type="button" class="retry-button correct" data-correct-toggle="${escapeHtml(key)}">Correct it</button>
      </div>
      <div class="correction-box" id="correction-${escapeHtml(key)}" hidden>
        <label class="field-label" for="correction-text-${escapeHtml(key)}">Type or speak the correct ingredients</label>
        <textarea id="correction-text-${escapeHtml(key)}" rows="2" placeholder="Example: no spinach, only eggs and paneer"></textarea>
        <div class="mic-row"><button type="button" class="mic-button" data-mic="correction-text-${escapeHtml(key)}" aria-label="Speak the correction instead of typing"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7" stroke-linecap="round"/></svg><span>Speak</span></button><span class="mic-hint">Tap Speak, talk, tap Stop. Words will come in the box.</span></div>
        <button type="button" class="primary-button correction-submit" data-correct-submit="${escapeHtml(fridgeId)}" data-context="${escapeHtml(context)}" data-kind="fridge" data-key="${escapeHtml(key)}">Check again with correction</button>
      </div>
      <p class="status retry-status" role="status" aria-live="polite"></p>
    </div>`;
}

function plateResultHtml(result, context = '', options = {}) {
  if (!result.isFood) {
    return `<article class="result-card"><h2>${escapeHtml(result.title)}</h2>${retryHtml(result, context)}<p>${escapeHtml(result.verdict || 'This does not look like food. Please add a clear plate photo.')}</p>${context === 'scan' ? '<button type="button" class="secondary-button" data-scan-another>Scan another plate</button>' : ''}</article>`;
  }
  const quantity = quantityHtml(result);
  const foods = quantity ? '' : `
      <h3>Foods in your plate</h3>
      <ul class="food-list">${result.foods.map((food) => `
        <li>
          <div><strong>${escapeHtml(food.name)}</strong><p>${escapeHtml(food.portion)}${food.note ? ` · ${escapeHtml(food.note)}` : ''}</p></div>
          <div class="food-numbers">${formatNumber(food.calories)} cal<br><span class="small">${formatNumber(food.protein)}g protein</span></div>
        </li>`).join('')}</ul>`;
  const seen = [];
  isRepeat(result.verdict, seen);
  const goodPoints = dedupePoints(result.goodPoints, seen);
  const tips = dedupePoints(result.tips, seen);
  const swaps = (result.swaps || []).filter(
    (swap) => !isRepeat(`${swap.tryThis} ${swap.why}`, seen));
  const swapsHtml = swaps.map((swap) => `
    <div class="swap"><strong>Instead of ${escapeHtml(swap.instead)}, try ${escapeHtml(swap.tryThis)}.</strong><p>${escapeHtml(swap.why)}</p></div>`).join('');
  const details = `${foods}${quantity}
      ${goodPoints.length ? `<h3>Good points</h3>${listHtml(goodPoints)}` : ''}
      ${tips.length ? `<h3>Simple action tips</h3>${listHtml(tips, true)}` : ''}
      ${swapsHtml ? `<h3>Healthier swaps</h3>${swapsHtml}` : ''}`;
  if (options.detailsOnly) {
    return `<article class="result-card details-card">${details}</article>`;
  }
  const warning = Number(result.calories) > 500
    ? `<p class="calorie-warning">This is more than 500 calories (${formatNumber(result.calories)} calories). Eat slowly, or eat only some of it.</p>` : '';
  // One clear flow at the top: predicted correctly? then Did you eat it?
  return `
    <article class="result-card">
      <div class="score-row">
        <div class="score-ring" style="--score:${Number(result.score) || 0}"><div><strong>${formatNumber(result.score)}</strong><span>health score</span></div></div>
        <div><h2>${escapeHtml(result.title)}</h2><p class="score-label">${formatNumber(result.score)}/100 · ${scoreLabel(result.score)}</p><p class="verdict">${escapeHtml(result.verdict)}</p>
        <p class="top-numbers"><strong>${formatNumber(result.calories)} calories</strong> · ${formatNumber(result.protein)}g protein</p></div>
      </div>
      ${warning}
      <div class="result-flow">${retryHtml(result, context)}${consumptionHtml(result)}</div>
      <div class="macro-grid">
        ${macroHtml('Calories', result.calories, '', state.goals.calories)}
        ${macroHtml('Protein', result.protein, 'g', state.goals.protein)}
        ${macroHtml('Carbs', result.carbs, 'g')}
        ${macroHtml('Fat', result.fat, 'g')}
        ${macroHtml('Fibre', result.fibre, 'g')}
        ${macroHtml('Sugar', result.sugar, 'g')}
      </div>
      <details class="result-details"><summary>See details</summary>${details}</details>
      ${context === 'scan' ? '<button type="button" class="secondary-button" data-scan-another>Scan another plate</button>' : ''}
    </article>`;
}

function fridgeResultHtml(result, context = '') {
  const fridgeId = result.id;
  const meals = result.meals.map((meal, index) => `
    <article class="result-card meal-card">
      <p class="eyebrow meal-eyebrow">Meal ${index + 1}</p>
      <h2>${escapeHtml(meal.name)}</h2>
      <p>${escapeHtml(meal.whyGood)}</p>
      <div class="meal-meta">
        <div><strong>${formatNumber(meal.timeMinutes)} min</strong><span>time</span></div>
        <div><strong>${formatNumber(meal.calories)}</strong><span>calories</span></div>
        <div><strong>${formatNumber(meal.protein)}g</strong><span>protein</span></div>
      </div>
      ${meal.ingredientsUsed.length ? `<p class="ingredient-line"><strong>Uses:</strong> ${meal.ingredientsUsed.map(escapeHtml).join(', ')}</p>` : ''}
      <details><summary>Easy steps</summary>${listHtml(meal.steps, true)}</details>
      ${fridgeId ? `<button type="button" class="primary-button ate-meal-button" data-ate-meal="${escapeHtml(fridgeId)}" data-meal-index="${index}">I ate this meal</button>` : ''}
    </article>`).join('');
  return `
    ${result.ingredientsFound.length ? `<article class="result-card"><h2>Ingredients found</h2><p>${result.ingredientsFound.map(escapeHtml).join(', ')}</p>${result.note ? `<p class="muted">${escapeHtml(result.note)}</p>` : ''}${fridgeRetryHtml(result, context)}</article>` : fridgeRetryHtml(result, context)}
    ${meals}`;
}

// ------------------------------------------------------------ backend calls

async function analyzePlate() {
  const button = $('#analyze-plate');
  const description = $('#plate-text').value.trim();
  if (!state.plateFile && !description) {
    setStatus('#scan-status', 'Please add a plate photo or write what you ate.', true);
    $('#plate-result').innerHTML = errorCardHtml(
      'Please add a plate photo or write what you ate.', 'plate');
    $('#plate-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    return;
  }
  showLoading($('#plate-result'), 'Checking your plate…');

  // FormData sends the photo file + words to the Python backend together.
  const form = new FormData();
  if (state.plateFile) form.append('image', state.plateFile);
  if (description) form.append('description', description);
  form.append('local_date', localDateKey());

  button.disabled = true;
  button.textContent = 'Checking your plate…';
  setStatus('#scan-status', 'The AI is looking at your plate. This can take a little time.');
  try {
    const result = await apiStream('/api/analyze-plate/stream', form, $('#plate-result'), '/api/analyze-plate');
    state.lastPlateId = result.id;
    state.lastPlateFile = state.plateFile;
    state.lastPlateDescription = description;
    $('#plate-result').innerHTML = plateResultHtml(result, 'scan');
    setStatus('#scan-status', 'Done. Now tell us: are you eating this?');
    $('#plate-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    loadHistory(); // refresh Today + History from the backend
  } catch (error) {
    $('#plate-result').innerHTML = errorCardHtml(error.message, 'plate');
    setStatus('#scan-status', error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = 'Check my plate';
  }
}

async function getFridgeMeals() {
  const button = $('#get-fridge-meals');
  const typed = $('#fridge-text').value.trim();
  const ingredients = [...state.selectedIngredients, typed].filter(Boolean).join(', ');
  if (!state.fridgeFiles.length && !ingredients) {
    setStatus('#fridge-status', 'Please add fridge photos, write, or speak your ingredients.', true);
    $('#fridge-result').innerHTML = errorCardHtml(
      'Please add fridge photos, write, or speak your ingredients.', 'fridge');
    $('#fridge-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    return;
  }
  showLoading($('#fridge-result'), 'Finding healthy meals…');

  const form = new FormData();
  // All fridge photos go in ONE request, so the AI checks them together.
  state.fridgeFiles.forEach((file) => form.append('images', file));
  if (ingredients) form.append('ingredients', ingredients);
  form.append('local_date', localDateKey());

  button.disabled = true;
  button.textContent = 'Finding healthy meals…';
  setStatus('#fridge-status', 'The AI is checking your ingredients. This can take a little time.');
  try {
    const result = await apiStream('/api/fridge-meals/stream', form, $('#fridge-result'), '/api/fridge-meals');
    state.lastFridgeId = result.id;
    $('#fridge-result').innerHTML = fridgeResultHtml(result, 'fridge');
    setStatus('#fridge-status', 'Done. Your meal ideas are saved in History.');
    $('#fridge-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    loadHistory();
  } catch (error) {
    $('#fridge-result').innerHTML = errorCardHtml(error.message, 'fridge');
    setStatus('#fridge-status', error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = 'Give me 3 healthy meals';
  }
}

// ------------------------------------------------------- history and goals
// History, Today totals and goals all come from the Python backend.

function historyItemHtml(item) {
  const date = new Date(item.createdAt);
  const when = Number.isNaN(date.getTime()) ? item.localDate
    : date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const image = item.imageDataUrl
    ? `<img class="history-thumb compact" src="${escapeHtml(item.imageDataUrl)}" alt="Saved scan photo">` : '';
  if (item.kind === 'fridge') {
    return `
      <article class="history-card compact-card">
        <div class="history-top"><div><h3>Fridge meal ideas</h3><p class="small">${escapeHtml(when)}</p></div><button class="delete-button" data-delete="${escapeHtml(item.id)}" type="button">Delete</button></div>
        ${image}
        <p>${item.result.meals.map((meal) => escapeHtml(meal.name)).join(' · ')}</p>
        <details><summary>See meals and steps</summary>${fridgeResultHtml({ ...item.result, id: item.id }, 'history')}</details>
      </article>`;
  }
  const result = { ...item.result, id: item.id, consumed: item.consumed };
  const pending = item.consumed === null;
  const flow = `<div class="result-flow">${retryHtml(result, 'history')}${consumptionHtml(result)}</div>`;
  return `
    <article class="history-card compact-card">
      <div class="history-top"><div><h3>${escapeHtml(result.title)}</h3><p class="small">${escapeHtml(when)}</p></div><button class="delete-button" data-delete="${escapeHtml(item.id)}" type="button">Delete</button></div>
      ${image}
      <p><strong>${formatNumber(result.calories)} calories</strong> · ${formatNumber(result.protein)}g protein · Score ${formatNumber(result.score)}/100 · ${scoreLabel(result.score)} ${consumedBadge(item.consumed)}</p>
      ${pending ? flow : ''}
      <details><summary>See full result</summary>${pending ? '' : flow}${plateResultHtml(result, '', { detailsOnly: true })}</details>
    </article>`;
}

function historyGroupLabel(localDate) {
  if (localDate === localDateKey()) return 'Today';
  const yesterday = new Date(); yesterday.setDate(yesterday.getDate() - 1);
  if (localDate === localDateKey(yesterday)) return 'Yesterday';
  const date = new Date(`${localDate}T00:00:00`);
  return Number.isNaN(date.getTime()) ? localDate
    : date.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' });
}

async function loadHistory() {
  if (!$('#history-list').innerHTML.trim()) {
    $('#history-list').innerHTML =
      '<div class="card empty"><h3>Loading history…</h3></div>';
  }
  // History and Dashboard load separately: if one is slow or fails,
  // the other still shows and the Scan screen stays usable.
  const [historyResult, dashboardResult] = await Promise.allSettled([
    api('/api/history', { timeoutMs: 12000 }),
    api(`/api/dashboard?local_date=${localDateKey()}`, { timeoutMs: 12000 }),
  ]);
  try {
    if (dashboardResult.status === 'fulfilled') {
      const dashboard = dashboardResult.value;
      state.goals = dashboard.goals;
      renderDashboard(dashboard);
      setHeroToday(dashboard.today.calories, dashboard.today.protein);
      $('#calorie-goal').value = dashboard.goals.calories;
      $('#protein-goal').value = dashboard.goals.protein;
    } else {
      setHeroToday(null);
      $('#dashboard-empty').innerHTML =
        '<div class="empty-inline"><p>Dashboard could not load. You can still scan food.</p><button type="button" class="primary-button" data-reload-data>Try again</button></div>';
    }
    if (historyResult.status === 'rejected') throw historyResult.reason;
    const history = historyResult.value;
    if (!history.length) {
      $('#history-list').innerHTML = '<div class="card empty"><h3>No scans yet</h3><p>Your first real plate or fridge scan will come here.</p><button type="button" class="primary-button" data-scan-first>Scan your first plate</button></div>';
    } else {
      let lastGroup = '';
      $('#history-list').innerHTML = history.map((item) => {
        const group = historyGroupLabel(item.localDate);
        const heading = group !== lastGroup ? `<h3 class="history-group">${escapeHtml(group)}</h3>` : '';
        lastGroup = group;
        return heading + historyItemHtml(item);
      }).join('');
    }
    document.querySelectorAll('[data-delete]').forEach((button) => {
      button.addEventListener('click', async () => {
        if (!window.confirm('Delete this scan? This cannot be undone.')) return;
        await api(`/api/history/${button.dataset.delete}`, { method: 'DELETE' });
        loadHistory();
      });
    });
  } catch (error) {
    $('#history-list').innerHTML =
      `<div class="card empty"><h3>History could not load</h3><p>${escapeHtml(error.message)}</p><button type="button" class="primary-button" data-reload-data>Try again</button></div>`;
  }
}

function renderDashboard(dashboard) {
  $('#dash-today-calories').textContent = formatNumber(dashboard.today.calories);
  $('#dash-today-protein').textContent = `${formatNumber(dashboard.today.protein)}g`;
  $('#dash-today-meals').textContent = String(dashboard.today.meals);
  $('#calories-left').textContent = formatNumber(dashboard.caloriesLeft ?? Math.max(0, dashboard.goals.calories - dashboard.today.calories));
  $('#dash-calorie-progress').style.width = `${Math.min(100, (dashboard.today.calories / dashboard.goals.calories) * 100)}%`;
  $('#dash-protein-progress').style.width = `${Math.min(100, (dashboard.today.protein / dashboard.goals.protein) * 100)}%`;
  $('#dash-calorie-progress-text').textContent = `${formatNumber(dashboard.today.calories)} / ${formatNumber(dashboard.goals.calories)}`;
  $('#dash-protein-progress-text').textContent = `${formatNumber(dashboard.today.protein)}g / ${formatNumber(dashboard.goals.protein)}g`;
  $('#week-calories').textContent = formatNumber(dashboard.weekCalories);
  $('#week-average').textContent = formatNumber(Math.round(dashboard.averageCalories));
  $('#week-protein').textContent = `${formatNumber(dashboard.weekProtein)}g`;
  const pending = dashboard.pendingMeals || 0;
  $('#pending-reminder').innerHTML = pending
    ? `<p class="pending-banner">${pending} meal${pending > 1 ? 's' : ''} waiting: did you eat ${pending > 1 ? 'them' : 'it'}? Check History or your scan result.</p>` : '';
  $('#dashboard-empty').innerHTML = dashboard.weekMeals === 0 && !pending
    ? '<div class="empty-inline"><p>No meal counted yet this week.</p><button type="button" class="primary-button" data-scan-first>Scan your first plate</button></div>' : '';
  const max = Math.max(1, dashboard.goals.calories, ...dashboard.days.map((day) => day.calories));
  const goalHeight = Math.min(100, (dashboard.goals.calories / max) * 100);
  $('#week-chart').innerHTML = dashboard.days.map((day) => {
    const date = new Date(`${day.localDate}T00:00:00`);
    const label = date.toLocaleDateString(undefined, { weekday: 'short' });
    const height = Math.max(3, (day.calories / max) * 100);
    const todayClass = day.localDate === dashboard.localDate ? ' today' : '';
    return `<div class="week-day${todayClass}"><span class="week-value">${formatNumber(day.calories)}</span><div class="week-bar-wrap"><span class="goal-marker" style="bottom:${goalHeight}%" title="Daily goal ${formatNumber(dashboard.goals.calories)} calories"></span><span class="week-bar" style="height:${height}%"></span></div><span class="week-label">${escapeHtml(label)}</span></div>`;
  }).join('');
}

// Retry a scan that looks wrong. In this session we resend the
// original photo; from History the backend uses the saved photo.
// A correction text is trusted over the photo by the model.
async function retryScan(scanId, correction, button) {
  const context = button.dataset.context || '';
  const kind = button.dataset.kind || 'plate';
  const card = button.closest('article');
  const message = correction
    ? 'Scanning again with your correction…'
    : 'Scanning again…';
  // Refresh the page area: old answer goes off first, loading shows,
  // then the new answer comes in the same place.
  if (kind === 'fridge' && context !== 'history') {
    showLoading($('#fridge-result'), message);
  } else if (context === 'history' && card) {
    card.innerHTML = `<div class="loading-card" role="status" aria-live="polite"><div class="spinner" aria-hidden="true"></div><p>${message}</p><p class="stream-live" aria-live="polite"></p></div>`;
    card.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } else {
    showLoading($('#plate-result'), message);
  }
  const status = null;
  const form = new FormData();
  if (String(state.lastPlateId) === String(scanId)) {
    if (state.lastPlateFile) form.append('image', state.lastPlateFile);
    if (state.lastPlateDescription) form.append('description', state.lastPlateDescription);
  }
  if (correction) form.append('correction', correction);
  button.disabled = true;
  try {
    const streamBox = kind === 'fridge' && context !== 'history' ? $('#fridge-result')
      : context === 'history' && card ? card : $('#plate-result');
    const result = await apiStream(`/api/history/${scanId}/retry/stream`, form, streamBox, `/api/history/${scanId}/retry`);
    if (kind === 'fridge') {
      if (context !== 'history') {
        $('#fridge-result').innerHTML = fridgeResultHtml(result, 'fridge');
        $('#fridge-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    } else if (context !== 'history' || String(state.lastPlateId) === String(scanId)) {
      $('#plate-result').innerHTML = plateResultHtml(result, 'scan');
      $('#plate-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    setStatus('#scan-status', correction
      ? 'Done. Food prediction updated with your correction.'
      : 'Done. Food prediction updated.');
    loadHistory();
  } catch (error) {
    if (kind === 'fridge' && context !== 'history') {
      $('#fridge-result').innerHTML = errorCardHtml(error.message, 'fridge');
      setStatus('#fridge-status', error.message, true);
    } else {
      if (context !== 'history') $('#plate-result').innerHTML = errorCardHtml(error.message, 'plate');
      setStatus('#scan-status', error.message, true);
    }
    loadHistory(); // restore history card if retry failed there
  } finally {
    button.disabled = false;
  }
}


// ---------------------------------------------------------- voice input
// Tap Speak, talk, tap Stop. The recording goes to the Python
// backend, the voice service turns it into text, and the text lands in
// the typing box. The user checks it before submitting, so speech
// is never sent to the AI without the user seeing it first.
let activeRecording = null;

function micStatus(button, message, isError = false) {
  const box = button.closest('.retry-box');
  const element = button.dataset.micStatus
    ? $(button.dataset.micStatus)
    : box?.querySelector('.retry-status');
  if (element) {
    element.textContent = message;
    element.classList.toggle('error', isError);
  }
}

function recordingMimeType() {
  // iPhone Safari records MP4; Chrome records WebM. the voice service takes both.
  const choices = [
    'audio/mp4', 'audio/webm;codecs=opus', 'audio/webm',
    'audio/ogg;codecs=opus', 'audio/ogg',
  ];
  return choices.find((type) => window.MediaRecorder?.isTypeSupported?.(type)) || '';
}

async function toggleRecording(button) {
  if (activeRecording) {
    if (activeRecording.button === button) {
      activeRecording.recognition?.stop();
      if (activeRecording.recorder) activeRecording.recorder.stop();
      else finishSpeechOnly(button);
    }
    return; // one recording at a time
  }
  const target = document.getElementById(button.dataset.mic);
  if (!target) return;
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const canRecord = Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
  if (!canRecord && !Recognition) {
    micStatus(button, 'Voice is not supported in this browser. Please type instead.', true);
    return;
  }

  // Live words while speaking: browser speech recognition shows
  // interim words in the box as the user talks (streaming). The
  // recording still goes to the voice service on Stop for the final,
  // more accurate text; if voice service fails, the live words stay.
  const baseText = target.value.trim();
  let liveText = '';
  let recognition = null;
  if (Recognition) {
    try {
      recognition = new Recognition();
      recognition.lang = 'en-IN';
      recognition.interimResults = true;
      recognition.continuous = true;
      recognition.onresult = (event) => {
        let finalText = '';
        let interimText = '';
        for (const item of event.results) {
          if (item.isFinal) finalText += item[0].transcript;
          else interimText += item[0].transcript;
        }
        liveText = `${finalText} ${interimText}`.trim();
        target.value = [baseText, liveText].filter(Boolean).join(' ');
        micStatus(button, 'Listening… your words are coming live. Tap Stop when done.');
      };
      recognition.onerror = () => { /* voice fallback still runs */ };
      recognition.start();
    } catch { recognition = null; }
  }

  if (!canRecord) {
    // Speech-recognition-only browser: live words are the result.
    activeRecording = { recorder: null, recognition, button, target, baseText,
      get liveText() { return liveText; } };
    button.classList.add('recording');
    button.querySelector('span').textContent = 'Stop';
    micStatus(button, 'Listening… your words are coming live. Tap Stop when done.');
    return;
  }

  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch {
    recognition?.stop();
    micStatus(button, 'Microphone permission is off. Please allow the microphone, or type instead.', true);
    return;
  }
  const mimeType = recordingMimeType();
  const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
  const chunks = [];
  recorder.addEventListener('dataavailable', (event) => {
    if (event.data.size) chunks.push(event.data);
  });
  recorder.addEventListener('stop', async () => {
    stream.getTracks().forEach((track) => track.stop());
    activeRecording = null;
    button.classList.remove('recording');
    button.querySelector('span').textContent = button.dataset.micLabel || 'Speak';
    const type = recorder.mimeType || mimeType || 'audio/webm';
    const extension = type.includes('mp4') ? 'm4a'
      : type.includes('ogg') ? 'ogg' : 'webm';
    const blob = new Blob(chunks, { type });
    if (!blob.size) {
      if (!liveText) micStatus(button, 'We could not hear any words. Please try again, or type instead.', true);
      return;
    }
    button.disabled = true;
    micStatus(button, 'Checking your words…');
    try {
      const form = new FormData();
      form.append('audio', new File([blob], `voice.${extension}`, { type }));
      const result = await api('/api/transcribe', { method: 'POST', body: form });
      const heard = (result.text || '').trim();
      if (!heard) throw new Error('empty');
      target.value = [baseText, heard].filter(Boolean).join(' ');
      target.focus();
      micStatus(button, 'Done. Check the words, then continue.');
    } catch {
      // Keep the live-streamed words if voice service could not finish.
      if (liveText) {
        target.value = [baseText, liveText].filter(Boolean).join(' ');
        micStatus(button, 'Done. Check the words, then continue.');
      } else {
        micStatus(button, 'We could not hear any words. Please try again, or type instead.', true);
      }
    } finally {
      button.disabled = false;
    }
  });
  activeRecording = { recorder, recognition, button };
  recorder.start();
  button.classList.add('recording');
  button.querySelector('span').textContent = 'Stop';
  micStatus(button, 'Listening… speak now, then tap Stop.');
}

function finishSpeechOnly(button) {
  const session = activeRecording;
  activeRecording = null;
  button.classList.remove('recording');
  button.querySelector('span').textContent = button.dataset.micLabel || 'Speak';
  if (session?.liveText) {
    session.target.focus();
    micStatus(button, 'Done. Check the words, then continue.');
  } else {
    micStatus(button, 'We could not hear any words. Please try again, or type instead.', true);
  }
}

// One click handler for consumed choice, Retry, and Correct it buttons,
// in the scan result and in History.
function switchView(view) {
  document.querySelectorAll('.tab').forEach((item) => item.classList.toggle('active', item.dataset.view === view));
  document.querySelectorAll('.view').forEach((item) => {
    item.classList.toggle('active', item.id === `view-${view}`);
  });
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function clearPlateScan() {
  state.plateFile = null;
  state.lastPlateId = null;
  state.lastPlateFile = null;
  state.lastPlateDescription = '';
  $('#plate-photo').value = '';
  const library = $('#plate-photo-library'); if (library) library.value = '';
  const preview = $('#plate-preview');
  preview.removeAttribute('src'); preview.hidden = true;
  $('#plate-photo-label').hidden = false;
  $('#remove-plate-photo').hidden = true;
  $('#retake-plate-photo').hidden = true;
  $('#plate-text').value = '';
  $('#plate-result').innerHTML = '';
  setStatus('#scan-status', 'Ready for a new plate.');
  switchView('scan');
}

document.addEventListener('click', async (event) => {
  const shortcut = event.target.closest('[data-shortcut]');
  if (shortcut) {
    if (shortcut.dataset.shortcut === 'fridge') switchView('fridge');
    else {
      switchView('scan');
      if (shortcut.dataset.shortcut === 'speak') {
        document.querySelector('[data-mic="plate-text"]')?.focus();
        $('#plate-text').scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }
    return;
  }
  if (event.target.closest('[data-scan-another]') || event.target.closest('[data-scan-first]')) {
    clearPlateScan();
    return;
  }
  const errorRetry = event.target.closest('[data-error-retry]');
  if (errorRetry) {
    if (errorRetry.dataset.errorRetry === 'fridge') getFridgeMeals();
    else analyzePlate();
    return;
  }
  const ateMeal = event.target.closest('[data-ate-meal]');
  if (ateMeal) {
    ateMeal.disabled = true;
    try {
      const logged = await api(`/api/history/${ateMeal.dataset.ateMeal}/ate-meal`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mealIndex: Number(ateMeal.dataset.mealIndex), localDate: localDateKey() }),
      });
      ateMeal.textContent = `Added to dashboard: ${logged.title}`;
      setStatus('#fridge-status', 'Added to your dashboard.');
      loadHistory();
    } catch (error) {
      ateMeal.disabled = false;
      setStatus('#fridge-status', error.message, true);
    }
    return;
  }
  const micButton = event.target.closest('[data-mic]');
  if (micButton) {
    toggleRecording(micButton);
    return;
  }
  const yesButton = event.target.closest('[data-predicted-yes]');
  if (yesButton) {
    yesButton.disabled = true;
    try {
      await api(`/api/history/${yesButton.dataset.scanId}/prediction`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirmed: true }),
      });
      const box = yesButton.closest('.retry-box');
      if (box) {
        yesButton.remove();
        box.querySelector('h3')?.insertAdjacentHTML('afterend', '<p class="predicted-ok">Great, food predicted correctly.</p>');
      }
      loadHistory();
    } catch (error) {
      yesButton.disabled = false;
      const status = yesButton.closest('.retry-box')?.querySelector('.retry-status');
      if (status) status.textContent = error.message;
    }
    return;
  }
  const toggle = event.target.closest('[data-correct-toggle]');
  if (toggle) {
    const box = document.getElementById(`correction-${toggle.dataset.correctToggle}`);
    if (box) {
      box.hidden = !box.hidden;
      if (!box.hidden) box.querySelector('textarea')?.focus();
    }
    return;
  }
  const retryButton = event.target.closest('[data-retry]');
  if (retryButton) {
    retryScan(retryButton.dataset.retry, '', retryButton);
    return;
  }
  const correctButton = event.target.closest('[data-correct-submit]');
  if (correctButton) {
    const text = document.getElementById(
      `correction-text-${correctButton.dataset.key}`)?.value.trim();
    if (!text) {
      const status = correctButton.closest('.retry-box')?.querySelector('.retry-status');
      if (status) status.textContent = 'Please type the correct food first.';
      return;
    }
    retryScan(correctButton.dataset.correctSubmit, text, correctButton);
    return;
  }
  const button = event.target.closest('[data-eat]');
  if (!button) return;
  const scanId = button.dataset.eat;
  const consumed = button.dataset.consumed === 'true';
  button.disabled = true;
  try {
    await api(`/api/history/${scanId}/consumption`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ consumed }),
    });
    setStatus('#scan-status', consumed
      ? 'Added to your dashboard.'
      : 'Okay, not added to your dashboard.');
    // Refresh the choice boxes, Today, Dashboard and History badges.
    document.querySelectorAll(`#consumption-${CSS.escape(scanId)}`).forEach((box) => {
      box.querySelectorAll('.eat-button').forEach((item) => {
        item.classList.toggle('selected', (item.dataset.consumed === 'true') === consumed);
      });
    });
    loadHistory();
  } catch (error) {
    setStatus('#scan-status', error.message, true);
  } finally {
    button.disabled = false;
  }
});

async function saveGoals() {
  const calories = Number($('#calorie-goal').value);
  const protein = Number($('#protein-goal').value);
  if (!Number.isFinite(calories) || calories < 500 || !Number.isFinite(protein) || protein < 10) {
    setStatus('#goal-status', 'Please write a daily goal of at least 500 calories and 10g protein.', true);
    return;
  }
  try {
    await api('/api/goals', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ calories, protein }),
    });
    setStatus('#goal-status', 'Goals saved.');
    loadHistory();
  } catch (error) {
    setStatus('#goal-status', error.message, true);
  }
}

// Banner today chip: calories/protein eaten today. No model details shown.
function setHeroToday(calories, protein = 0) {
  const element = $('#hero-today');
  if (!element) return;
  if (calories === null || calories === undefined) {
    element.textContent = 'Today: tap to retry';
    return;
  }
  const cal = Math.round(calories || 0);
  element.textContent = cal > 0
    ? `Today: ${cal} cal \u00b7 ${Math.round(protein || 0)}g protein`
    : 'Today: no meal counted yet';
}

async function loadHeroToday() {
  // Never block the app on this chip: 8 second limit, then a
  // tappable retry message instead of endless "loading".
  try {
    const today = await api(`/api/today?local_date=${localDateKey()}`, { timeoutMs: 8000 });
    setHeroToday(today.calories, today.protein);
  } catch {
    setHeroToday(null);
  }
}

// ------------------------------------------------------------------- setup

function setupTabs() {
  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => switchView(tab.dataset.view));
  });
}

function setupIngredientChips() {
  const container = $('#ingredient-chips');
  container.innerHTML = COMMON_INGREDIENTS.map((name) => `<button class="chip" type="button" data-ingredient="${escapeHtml(name)}">${escapeHtml(name)}</button>`).join('');
  container.querySelectorAll('.chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      const name = chip.dataset.ingredient;
      if (state.selectedIngredients.has(name)) state.selectedIngredients.delete(name);
      else state.selectedIngredients.add(name);
      chip.classList.toggle('selected', state.selectedIngredients.has(name));
      renderSelectedIngredients();
    });
  });
  renderSelectedIngredients();
}

function renderSelectedIngredients() {
  const box = $('#selected-ingredients');
  if (!box) return;
  const names = [...state.selectedIngredients];
  box.innerHTML = names.length
    ? `<span class="small">Selected:</span> ${names.map((name) => `<button type="button" class="selected-chip" data-remove-ingredient="${escapeHtml(name)}" aria-label="Remove ${escapeHtml(name)}">${escapeHtml(name)} ×</button>`).join(' ')}`
    : '';
  box.querySelectorAll('[data-remove-ingredient]').forEach((button) => {
    button.addEventListener('click', () => {
      state.selectedIngredients.delete(button.dataset.removeIngredient);
      document.querySelectorAll('#ingredient-chips .chip').forEach((chip) => {
        chip.classList.toggle('selected', state.selectedIngredients.has(chip.dataset.ingredient));
      });
      renderSelectedIngredients();
    });
  });
}

// Register the main buttons first, and guard each setup step, so one
// setup problem can never leave Scan silently dead.
function safeSetup(name, fn) {
  try { fn(); } catch (error) { console.error(name, error); showAppError(); }
}
safeSetup('tabs', setupTabs);
safeSetup('ingredients', setupIngredientChips);
safeSetup('plate photo', () => setupPhoto({
  input: $('#plate-photo'),
  extraInputs: [$('#plate-photo-library')],
  preview: $('#plate-preview'),
  label: $('#plate-photo-label'),
  removeButton: $('#remove-plate-photo'),
  retakeButton: $('#retake-plate-photo'),
  stateKey: 'plateFile',
  status: '#scan-status',
}));
safeSetup('fridge photos', setupFridgePhotos);


// Fridge photos: up to 3 pictures, all checked together in one request.
// Each thumbnail has Retake (replace this photo) and Remove.
let fridgeReplaceIndex = null;

function renderFridgePreviews() {
  const box = $('#fridge-previews');
  box.innerHTML = state.fridgeFiles.map((file, index) => `
    <figure class="fridge-thumb">
      <img src="${escapeHtml(file._previewUrl || '')}" alt="Fridge photo ${index + 1} preview">
      <figcaption>Photo ${index + 1}</figcaption>
      <div class="fridge-thumb-actions">
        <button type="button" class="fridge-thumb-button" data-fridge-retake="${index}" aria-label="Retake fridge photo ${index + 1}">Retake</button>
        <button type="button" class="fridge-thumb-button remove" data-fridge-remove="${index}" aria-label="Remove fridge photo ${index + 1}">Remove</button>
      </div>
    </figure>`).join('');
  $('#fridge-photo-count').textContent =
    `${state.fridgeFiles.length} of ${MAX_FRIDGE_PHOTOS} photos`;
  $('#remove-fridge-photos').hidden = !state.fridgeFiles.length;
  $('#fridge-add-label').textContent = state.fridgeFiles.length >= MAX_FRIDGE_PHOTOS
    ? '3 photos added (full)'
    : state.fridgeFiles.length ? 'Add one more photo' : 'Add fridge photos';
}

function setupFridgePhotos() {
  const input = $('#fridge-photo');
  const cameraInput = $('#fridge-photo-camera');
  renderFridgePreviews();

  async function onFridgeFiles(sourceInput) {
    const picked = [...(sourceInput.files || [])];
    sourceInput.value = '';
    if (!picked.length) { fridgeReplaceIndex = null; return; }

    const valid = [];
    for (const file of picked) {
      if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
        setStatus('#fridge-status', 'Please use JPG, PNG, or WebP photos.', true);
        continue;
      }
      if (file.size > 8 * 1024 * 1024) {
        setStatus('#fridge-status', 'One photo is too big. Please use photos under 8 MB.', true);
        continue;
      }
      valid.push(file);
    }
    if (!valid.length) { fridgeReplaceIndex = null; return; }

    // Room left: replacing one photo frees its slot first.
    const replacing = fridgeReplaceIndex !== null
      && fridgeReplaceIndex < state.fridgeFiles.length;
    const room = MAX_FRIDGE_PHOTOS - state.fridgeFiles.length + (replacing ? 1 : 0);
    if (valid.length > room) {
      setStatus('#fridge-status',
        `You can add at most 3 fridge photos. ${room > 0 ? `Only ${room} more can be added.` : 'Remove one photo first.'}`,
        true);
    }
    const accepted = valid.slice(0, Math.max(0, room));
    // Shrink each photo more (1024px) so 3 photos fit one upload.
    const ready = [];
    for (const file of accepted) {
      const small = await shrinkPhoto(file, 1024, 0.75);
      small._previewUrl = URL.createObjectURL(small);
      ready.push(small);
    }
    if (replacing && ready.length) {
      const old = state.fridgeFiles[fridgeReplaceIndex];
      if (old?._previewUrl) URL.revokeObjectURL(old._previewUrl);
      state.fridgeFiles.splice(fridgeReplaceIndex, 1, ready[0]);
      state.fridgeFiles.push(...ready.slice(1));
    } else {
      state.fridgeFiles.push(...ready);
    }
    fridgeReplaceIndex = null;
    renderFridgePreviews();
    if (ready.length) {
      setStatus('#fridge-status',
        `${state.fridgeFiles.length} fridge photo${state.fridgeFiles.length > 1 ? 's are' : ' is'} ready. All photos will be checked together.`);
    }
  }
  input.addEventListener('change', () => onFridgeFiles(input));
  cameraInput?.addEventListener('change', () => onFridgeFiles(cameraInput));

  $('#fridge-previews').addEventListener('click', (event) => {
    const remove = event.target.closest('[data-fridge-remove]');
    const retake = event.target.closest('[data-fridge-retake]');
    if (remove) {
      const [gone] = state.fridgeFiles.splice(Number(remove.dataset.fridgeRemove), 1);
      if (gone?._previewUrl) URL.revokeObjectURL(gone._previewUrl);
      renderFridgePreviews();
      setStatus('#fridge-status', '');
    } else if (retake) {
      fridgeReplaceIndex = Number(retake.dataset.fridgeRetake);
      setStatus('#fridge-status', 'Take or choose a new photo for this one.');
      (cameraInput || input).click();
    }
  });

  $('#remove-fridge-photos').addEventListener('click', () => {
    state.fridgeFiles.forEach((file) => {
      if (file._previewUrl) URL.revokeObjectURL(file._previewUrl);
    });
    state.fridgeFiles = [];
    renderFridgePreviews();
    setStatus('#fridge-status', '');
  });
}

// Photo buttons are <label for=...> so the native picker opens in webviews.
$('#clear-fridge')?.addEventListener('click', () => {
  state.fridgeFiles.forEach((file) => { if (file._previewUrl) URL.revokeObjectURL(file._previewUrl); });
  state.fridgeFiles = [];
  state.selectedIngredients.clear();
  document.querySelectorAll('#ingredient-chips .chip').forEach((chip) => chip.classList.remove('selected'));
  renderSelectedIngredients();
  $('#fridge-text').value = '';
  $('#fridge-result').innerHTML = '';
  renderFridgePreviews();
  setStatus('#fridge-status', 'Cleared. Add photos or ingredients again.');
});
$('#analyze-plate').addEventListener('click', analyzePlate);
$('#get-fridge-meals').addEventListener('click', getFridgeMeals);
$('#save-goals').addEventListener('click', saveGoals);

document.addEventListener('click', (event) => {
  if (event.target.closest('[data-reload-data]')) loadHistory();
});
$('#hero-today')?.addEventListener('click', loadHeroToday);
// Hard timer, independent of any fetch promise: the chip can never
// stay on "loading" for more than 9 seconds.
setTimeout(() => {
  const chip = $('#hero-today');
  if (chip && chip.textContent.includes('loading')) setHeroToday(null);
}, 9000);
safeSetup('history load', () => { loadHistory(); });
