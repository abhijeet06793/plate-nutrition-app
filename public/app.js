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
  fridgeFile: null,
  selectedIngredients: new Set(),
};

const $ = (selector) => document.querySelector(selector);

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

// One place that talks to the Python backend and turns errors into
// simple-English messages for the user.
async function api(path, options = {}) {
  const response = await fetch(path, options);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    let message = payload.error || payload.detail || 'Something went wrong. Please try again.';
    if (Array.isArray(message)) message = message[0]?.msg || 'Please check your input and try again.';
    throw new Error(message);
  }
  return payload;
}

// ------------------------------------------------------------- photo input

// Shrink a big phone photo before upload. Vercel accepts at most
// 4.5 MB per request, and a smaller photo also uploads faster and
// costs fewer model tokens. 1600 px is plenty to see the food.
async function shrinkPhoto(file) {
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    if (scale === 1 && file.size <= 3.5 * 1024 * 1024) return file;
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) =>
      canvas.toBlob(resolve, 'image/jpeg', 0.85));
    if (!blob) return file;
    return new File([blob], 'photo.jpg', { type: 'image/jpeg' });
  } catch {
    return file; // If shrinking fails, send the original photo.
  }
}

function setupPhoto({ input, preview, label, removeButton, stateKey, status }) {
  input.addEventListener('change', async () => {
    const file = input.files?.[0];
    if (!file) return;
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      input.value = '';
      setStatus(status, 'Please use a JPG, PNG, or WebP photo.', true);
      return;
    }
    if (file.size > 8 * 1024 * 1024) {
      input.value = '';
      setStatus(status, 'This photo is too big. Please use a photo under 8 MB.', true);
      return;
    }
    const ready = await shrinkPhoto(file);
    state[stateKey] = ready;
    preview.src = URL.createObjectURL(ready); // preview only, not saved here
    preview.hidden = false;
    label.hidden = true;
    removeButton.hidden = false;
    setStatus(status, 'Photo is ready.');
  });

  removeButton.addEventListener('click', () => {
    state[stateKey] = null;
    input.value = '';
    preview.removeAttribute('src');
    preview.hidden = true;
    label.hidden = false;
    removeButton.hidden = true;
    setStatus(status, '');
  });
}

// ---------------------------------------------------------- result display

function listHtml(items, ordered = false) {
  if (!items?.length) return '';
  const tag = ordered ? 'ol' : 'ul';
  return `<${tag}>${items.map((item) => `<li>${escapeHtml(item)}</li>`).join('')}</${tag}>`;
}

function macroHtml(label, value, unit, max) {
  const width = Math.max(0, Math.min(100, ((Number(value) || 0) / max) * 100));
  return `<div class="macro"><strong>${formatNumber(value)}${unit}</strong><span>${label}</span><div class="bar"><span style="width:${width}%"></span></div></div>`;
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
  const warning = Number(result.calories) > 500
    ? `<p class="calorie-warning">⚠️ This is more than 500 calories (${formatNumber(result.calories)} calories). Eat slowly, or eat only some of it.</p>`
    : '';
  const chosen = result.consumed === true
    ? '<p class="consumed-note">✅ Added to your dashboard.</p>'
    : result.consumed === false
      ? '<p class="consumed-note">Not added to your dashboard.</p>'
      : '';
  return `
    <div class="consumption-box" id="consumption-${escapeHtml(result.id)}">
      ${warning}
      <h3>Are you eating this?</h3>
      <p class="muted">Only food you ate is counted in your dashboard.</p>
      <div class="consumption-buttons">
        <button type="button" class="eat-button ${result.consumed === true ? 'selected' : ''}" data-eat="${escapeHtml(result.id)}" data-consumed="true">Yes, I ate it</button>
        <button type="button" class="eat-button not ${result.consumed === false ? 'selected' : ''}" data-eat="${escapeHtml(result.id)}" data-consumed="false">No, not eating</button>
      </div>
      ${chosen}
    </div>`;
}

function plateResultHtml(result) {
  if (!result.isFood) {
    return `<article class="result-card"><h2>${escapeHtml(result.title)}</h2><p>${escapeHtml(result.verdict || 'This does not look like food. Please add a clear plate photo.')}</p></article>`;
  }

  const foods = result.foods.map((food) => `
    <li>
      <div><strong>${escapeHtml(food.name)}</strong><p>${escapeHtml(food.portion)}${food.note ? ` · ${escapeHtml(food.note)}` : ''}</p></div>
      <div class="food-numbers">${formatNumber(food.calories)} cal<br><span class="small">${formatNumber(food.protein)}g protein</span></div>
    </li>`).join('');

  const swaps = result.swaps.map((swap) => `
    <div class="swap"><strong>Instead of ${escapeHtml(swap.instead)}, try ${escapeHtml(swap.tryThis)}.</strong><p>${escapeHtml(swap.why)}</p></div>`).join('');

  return `
    <article class="result-card">
      <div class="score-row">
        <div class="score-ring" style="--score:${Number(result.score) || 0}"><div><strong>${formatNumber(result.score)}</strong><span>health score</span></div></div>
        <div><h2>${escapeHtml(result.title)}</h2><p class="verdict">${escapeHtml(result.verdict)}</p></div>
      </div>
      <div class="macro-grid">
        ${macroHtml('Calories', result.calories, '', 1000)}
        ${macroHtml('Protein', result.protein, 'g', 60)}
        ${macroHtml('Carbs', result.carbs, 'g', 120)}
        ${macroHtml('Fat', result.fat, 'g', 60)}
        ${macroHtml('Fibre', result.fibre, 'g', 20)}
        ${macroHtml('Sugar', result.sugar, 'g', 50)}
      </div>
      <h3>Foods in your plate</h3>
      <ul class="food-list">${foods}</ul>
      ${result.goodPoints.length ? `<h3>Good points</h3>${listHtml(result.goodPoints)}` : ''}
      ${result.tips.length ? `<h3>3 simple action tips</h3>${listHtml(result.tips, true)}` : ''}
      ${swaps ? `<h3>Healthier swaps</h3>${swaps}` : ''}
      ${consumptionHtml(result)}
    </article>`;
}

function fridgeResultHtml(result) {
  const meals = result.meals.map((meal, index) => `
    <article class="result-card meal-card">
      <p class="eyebrow" style="color:#65a30d !important">Meal ${index + 1}</p>
      <h2>${escapeHtml(meal.name)}</h2>
      <p>${escapeHtml(meal.whyGood)}</p>
      <div class="meal-meta">
        <div><strong>${formatNumber(meal.timeMinutes)} min</strong><span>time</span></div>
        <div><strong>${formatNumber(meal.calories)}</strong><span>calories</span></div>
        <div><strong>${formatNumber(meal.protein)}g</strong><span>protein</span></div>
      </div>
      ${meal.ingredientsUsed.length ? `<p class="ingredient-line"><strong>Uses:</strong> ${meal.ingredientsUsed.map(escapeHtml).join(', ')}</p>` : ''}
      <h3>Easy steps</h3>
      ${listHtml(meal.steps, true)}
    </article>`).join('');

  return `
    ${result.ingredientsFound.length ? `<article class="result-card"><h2>Ingredients found</h2><p>${result.ingredientsFound.map(escapeHtml).join(', ')}</p>${result.note ? `<p class="muted">${escapeHtml(result.note)}</p>` : ''}</article>` : ''}
    ${meals}`;
}

// ------------------------------------------------------------ backend calls

async function analyzePlate() {
  const button = $('#analyze-plate');
  const description = $('#plate-text').value.trim();
  if (!state.plateFile && !description) {
    setStatus('#scan-status', 'Please add a plate photo or write what you ate.', true);
    return;
  }

  // FormData sends the photo file + words to the Python backend together.
  const form = new FormData();
  if (state.plateFile) form.append('image', state.plateFile);
  if (description) form.append('description', description);
  form.append('local_date', localDateKey());

  button.disabled = true;
  button.textContent = 'Checking your plate…';
  setStatus('#scan-status', 'The AI is looking at your plate. This can take a little time.');
  try {
    const result = await api('/api/analyze-plate', { method: 'POST', body: form });
    $('#plate-result').innerHTML = plateResultHtml(result);
    setStatus('#scan-status', 'Done. Now tell us: are you eating this?');
    $('#plate-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    loadHistory(); // refresh Today + History from the backend
  } catch (error) {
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
  if (!state.fridgeFile && !ingredients) {
    setStatus('#fridge-status', 'Please add a fridge photo or write your ingredients.', true);
    return;
  }

  const form = new FormData();
  if (state.fridgeFile) form.append('image', state.fridgeFile);
  if (ingredients) form.append('ingredients', ingredients);
  form.append('local_date', localDateKey());

  button.disabled = true;
  button.textContent = 'Finding healthy meals…';
  setStatus('#fridge-status', 'The AI is checking your ingredients. This can take a little time.');
  try {
    const result = await api('/api/fridge-meals', { method: 'POST', body: form });
    $('#fridge-result').innerHTML = fridgeResultHtml(result);
    setStatus('#fridge-status', 'Done. Your meal ideas are saved in History.');
    $('#fridge-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    loadHistory();
  } catch (error) {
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
  const when = Number.isNaN(date.getTime()) ? item.localDate : date.toLocaleString();
  const image = item.imageDataUrl
    ? `<img class="history-thumb" src="${escapeHtml(item.imageDataUrl)}" alt="Saved scan photo">`
    : '';

  if (item.kind === 'fridge') {
    return `
      <article class="history-card">
        <div class="history-top"><div><h3>🥦 Fridge meal ideas</h3><p class="small">${escapeHtml(when)}</p></div><button class="delete-button" data-delete="${escapeHtml(item.id)}" type="button">Delete</button></div>
        ${image}
        <p>${item.result.meals.map((meal) => escapeHtml(meal.name)).join(' · ')}</p>
        <details><summary>See meals and steps</summary>${fridgeResultHtml(item.result)}</details>
      </article>`;
  }

  const result = item.result;
  return `
    <article class="history-card">
      <div class="history-top"><div><h3>🍽️ ${escapeHtml(result.title)}</h3><p class="small">${escapeHtml(when)}</p></div><button class="delete-button" data-delete="${escapeHtml(item.id)}" type="button">Delete</button></div>
      ${image}
      <p><strong>${formatNumber(result.calories)} calories</strong> · ${formatNumber(result.protein)}g protein · Score ${formatNumber(result.score)}/100 ${consumedBadge(item.consumed)}</p>
      ${consumptionHtml({ ...result, id: item.id, consumed: item.consumed })}
      <details><summary>See full result</summary>${plateResultHtml(result)}</details>
    </article>`;
}

async function loadHistory() {
  try {
    const [history, today, dashboard] = await Promise.all([
      api('/api/history'),
      api(`/api/today?local_date=${localDateKey()}`),
      api(`/api/dashboard?local_date=${localDateKey()}`),
    ]);
    renderDashboard(dashboard);

    $('#today-calories').textContent = formatNumber(today.calories);
    $('#today-protein').textContent = `${formatNumber(today.protein)}g`;
    $('#today-meals').textContent = String(today.meals);
    $('#calorie-goal').value = today.goals.calories;
    $('#protein-goal').value = today.goals.protein;
    $('#calorie-progress').style.width = `${Math.min(100, (today.calories / today.goals.calories) * 100)}%`;
    $('#protein-progress').style.width = `${Math.min(100, (today.protein / today.goals.protein) * 100)}%`;
    $('#calorie-progress-text').textContent = `${formatNumber(today.calories)} / ${formatNumber(today.goals.calories)}`;
    $('#protein-progress-text').textContent = `${formatNumber(today.protein)}g / ${formatNumber(today.goals.protein)}g`;

    $('#history-list').innerHTML = history.length
      ? history.map(historyItemHtml).join('')
      : '<div class="card empty"><h3>No scans yet</h3><p>Your first real plate or fridge scan will come here.</p></div>';

    document.querySelectorAll('[data-delete]').forEach((button) => {
      button.addEventListener('click', async () => {
        await api(`/api/history/${button.dataset.delete}`, { method: 'DELETE' });
        loadHistory();
      });
    });
  } catch (error) {
    $('#history-list').innerHTML =
      `<div class="card empty"><h3>History could not load</h3><p>${escapeHtml(error.message)}</p></div>`;
  }
}

function renderDashboard(dashboard) {
  $('#dash-today-calories').textContent = formatNumber(dashboard.today.calories);
  $('#dash-today-protein').textContent = `${formatNumber(dashboard.today.protein)}g`;
  $('#dash-today-meals').textContent = String(dashboard.today.meals);
  $('#dash-calorie-progress').style.width = `${Math.min(100, (dashboard.today.calories / dashboard.goals.calories) * 100)}%`;
  $('#dash-protein-progress').style.width = `${Math.min(100, (dashboard.today.protein / dashboard.goals.protein) * 100)}%`;
  $('#dash-calorie-progress-text').textContent = `${formatNumber(dashboard.today.calories)} / ${formatNumber(dashboard.goals.calories)}`;
  $('#dash-protein-progress-text').textContent = `${formatNumber(dashboard.today.protein)}g / ${formatNumber(dashboard.goals.protein)}g`;
  $('#week-calories').textContent = formatNumber(dashboard.weekCalories);
  $('#week-average').textContent = formatNumber(Math.round(dashboard.averageCalories));
  $('#week-protein').textContent = `${formatNumber(dashboard.weekProtein)}g`;

  const max = Math.max(1, ...dashboard.days.map((day) => day.calories));
  $('#week-chart').innerHTML = dashboard.days.map((day) => {
    const date = new Date(`${day.localDate}T00:00:00`);
    const label = date.toLocaleDateString(undefined, { weekday: 'short' });
    const height = Math.max(3, (day.calories / max) * 100);
    const todayClass = day.localDate === dashboard.localDate ? ' today' : '';
    return `<div class="week-day${todayClass}"><span class="week-value">${formatNumber(day.calories)}</span><div class="week-bar-wrap"><span class="week-bar" style="height:${height}%"></span></div><span class="week-label">${escapeHtml(label)}</span></div>`;
  }).join('');
}

// One click handler for every "Yes, I ate it" / "No, not eating" button,
// in the scan result and in History.
document.addEventListener('click', async (event) => {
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

// Shows whether the AI model is set up on the backend (never the key).
async function loadModelStatus() {
  const element = $('#model-status');
  try {
    const health = await api('/api/health');
    element.textContent = health.configured
      ? `AI model ready: ${health.model || 'configured'}`
      : 'AI model is not set up yet. Add it in the .env file.';
  } catch {
    element.textContent = 'Backend is not reachable.';
  }
}

// ------------------------------------------------------------------- setup

function setupTabs() {
  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('.tab').forEach((item) => item.classList.toggle('active', item === tab));
      document.querySelectorAll('.view').forEach((view) => {
        view.classList.toggle('active', view.id === `view-${tab.dataset.view}`);
      });
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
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
    });
  });
}

setupTabs();
setupIngredientChips();
setupPhoto({
  input: $('#plate-photo'),
  preview: $('#plate-preview'),
  label: $('#plate-photo-label'),
  removeButton: $('#remove-plate-photo'),
  stateKey: 'plateFile',
  status: '#scan-status',
});
setupPhoto({
  input: $('#fridge-photo'),
  preview: $('#fridge-preview'),
  label: $('#fridge-photo-label'),
  removeButton: $('#remove-fridge-photo'),
  stateKey: 'fridgeFile',
  status: '#fridge-status',
});

$('#analyze-plate').addEventListener('click', analyzePlate);
$('#get-fridge-meals').addEventListener('click', getFridgeMeals);
$('#save-goals').addEventListener('click', saveGoals);

loadModelStatus();
loadHistory();
