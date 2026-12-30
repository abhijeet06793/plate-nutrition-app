'use strict';

const HISTORY_KEY = 'plateNutritionHistoryV1';
const GOALS_KEY = 'plateNutritionGoalsV1';
const COMMON_INGREDIENTS = [
  'Eggs', 'Paneer', 'Chicken', 'Dal', 'Rice', 'Roti', 'Spinach', 'Tomato',
  'Onion', 'Potato', 'Carrot', 'Peas', 'Curd', 'Milk', 'Oats', 'Beans',
];

const state = {
  plateImage: '',
  fridgeImage: '',
  selectedIngredients: new Set(),
};

const $ = (selector) => document.querySelector(selector);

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

function localDateKey(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function readJson(key, fallback) {
  try {
    const value = JSON.parse(localStorage.getItem(key));
    return value ?? fallback;
  } catch {
    return fallback;
  }
}

function getHistory() {
  const history = readJson(HISTORY_KEY, []);
  return Array.isArray(history) ? history : [];
}

function saveHistory(history) {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(history.slice(0, 100)));
  } catch {
    // A large photo can fill local storage. Keep the newest results without
    // photos rather than losing the whole history.
    const withoutPhotos = history.slice(0, 100).map((item) => ({ ...item, imageDataUrl: '' }));
    localStorage.setItem(HISTORY_KEY, JSON.stringify(withoutPhotos));
  }
}

function getGoals() {
  const goals = readJson(GOALS_KEY, {});
  return {
    calories: Math.max(500, Number(goals.calories) || 2000),
    protein: Math.max(10, Number(goals.protein) || 80),
  };
}

function setStatus(selector, message, isError = false) {
  const element = $(selector);
  element.textContent = message;
  element.classList.toggle('error', isError);
}

async function postJson(url, data) {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || 'Something went wrong. Please try again.');
  }
  return payload;
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('This photo could not be read. Please try another photo.'));
    reader.readAsDataURL(file);
  });
}

async function prepareImage(file) {
  if (!file) return '';
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
    throw new Error('Please use a JPG, PNG, or WebP photo.');
  }

  const original = await readFileAsDataUrl(file);
  const image = new Image();
  await new Promise((resolve, reject) => {
    image.onload = resolve;
    image.onerror = () => reject(new Error('This photo could not be opened. Please try another photo.'));
    image.src = original;
  });

  const maxSide = 1280;
  const scale = Math.min(1, maxSide / Math.max(image.naturalWidth, image.naturalHeight));
  if (scale === 1 && file.size < 2_500_000) return original;

  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL('image/jpeg', 0.85);
}

function setupPhoto({ input, preview, label, removeButton, stateKey, status }) {
  input.addEventListener('change', async () => {
    const file = input.files?.[0];
    if (!file) return;
    try {
      setStatus(status, 'Preparing your photo…');
      state[stateKey] = await prepareImage(file);
      preview.src = state[stateKey];
      preview.hidden = false;
      label.hidden = true;
      removeButton.hidden = false;
      setStatus(status, 'Photo is ready.');
    } catch (error) {
      input.value = '';
      setStatus(status, error.message, true);
    }
  });

  removeButton.addEventListener('click', () => {
    state[stateKey] = '';
    input.value = '';
    preview.removeAttribute('src');
    preview.hidden = true;
    label.hidden = false;
    removeButton.hidden = true;
    setStatus(status, '');
  });
}

function listHtml(items, ordered = false) {
  if (!items?.length) return '';
  const tag = ordered ? 'ol' : 'ul';
  return `<${tag}>${items.map((item) => `<li>${escapeHtml(item)}</li>`).join('')}</${tag}>`;
}

function macroHtml(label, value, unit, max) {
  const width = Math.max(0, Math.min(100, ((Number(value) || 0) / max) * 100));
  return `<div class="macro"><strong>${formatNumber(value)}${unit}</strong><span>${label}</span><div class="bar"><span style="width:${width}%"></span></div></div>`;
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

function addToHistory(kind, result, imageDataUrl) {
  const item = {
    id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
    kind,
    localDate: localDateKey(),
    createdAt: new Date().toISOString(),
    imageDataUrl: imageDataUrl || '',
    result,
  };
  saveHistory([item, ...getHistory()]);
  renderHistory();
}

async function analyzePlate() {
  const button = $('#analyze-plate');
  const description = $('#plate-text').value.trim();
  if (!state.plateImage && !description) {
    setStatus('#scan-status', 'Please add a plate photo or write what you ate.', true);
    return;
  }

  button.disabled = true;
  button.textContent = 'Checking your plate…';
  setStatus('#scan-status', 'The AI is looking at your plate. This can take a little time.');
  try {
    const result = await postJson('/api/analyze-plate', {
      imageDataUrl: state.plateImage || undefined,
      description: description || undefined,
    });
    $('#plate-result').innerHTML = plateResultHtml(result);
    if (result.isFood) addToHistory('plate', result, state.plateImage);
    setStatus('#scan-status', 'Done. Your result is saved in History.');
    $('#plate-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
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
  if (!state.fridgeImage && !ingredients) {
    setStatus('#fridge-status', 'Please add a fridge photo or write your ingredients.', true);
    return;
  }

  button.disabled = true;
  button.textContent = 'Finding healthy meals…';
  setStatus('#fridge-status', 'The AI is checking your ingredients. This can take a little time.');
  try {
    const result = await postJson('/api/fridge-meals', {
      imageDataUrl: state.fridgeImage || undefined,
      ingredients: ingredients || undefined,
    });
    $('#fridge-result').innerHTML = fridgeResultHtml(result);
    addToHistory('fridge', result, state.fridgeImage);
    setStatus('#fridge-status', 'Done. Your meal ideas are saved in History.');
    $('#fridge-result').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) {
    setStatus('#fridge-status', error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = 'Give me 3 healthy meals';
  }
}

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
      <p><strong>${formatNumber(result.calories)} calories</strong> · ${formatNumber(result.protein)}g protein · Score ${formatNumber(result.score)}/100</p>
      <details><summary>See full result</summary>${plateResultHtml(result)}</details>
    </article>`;
}

function renderHistory() {
  const history = getHistory();
  const goals = getGoals();
  const todayPlates = history.filter((item) => item.kind === 'plate' && item.localDate === localDateKey());
  const calories = todayPlates.reduce((sum, item) => sum + (Number(item.result.calories) || 0), 0);
  const protein = todayPlates.reduce((sum, item) => sum + (Number(item.result.protein) || 0), 0);

  $('#today-calories').textContent = formatNumber(calories);
  $('#today-protein').textContent = `${formatNumber(protein)}g`;
  $('#today-meals').textContent = String(todayPlates.length);
  $('#calorie-goal').value = goals.calories;
  $('#protein-goal').value = goals.protein;
  $('#calorie-progress').style.width = `${Math.min(100, (calories / goals.calories) * 100)}%`;
  $('#protein-progress').style.width = `${Math.min(100, (protein / goals.protein) * 100)}%`;
  $('#calorie-progress-text').textContent = `${formatNumber(calories)} / ${formatNumber(goals.calories)}`;
  $('#protein-progress-text').textContent = `${formatNumber(protein)}g / ${formatNumber(goals.protein)}g`;

  $('#history-list').innerHTML = history.length
    ? history.map(historyItemHtml).join('')
    : '<div class="card empty"><h3>No scans yet</h3><p>Your first real plate or fridge scan will come here.</p></div>';

  document.querySelectorAll('[data-delete]').forEach((button) => {
    button.addEventListener('click', () => {
      saveHistory(getHistory().filter((item) => item.id !== button.dataset.delete));
      renderHistory();
    });
  });
}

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
  stateKey: 'plateImage',
  status: '#scan-status',
});
setupPhoto({
  input: $('#fridge-photo'),
  preview: $('#fridge-preview'),
  label: $('#fridge-photo-label'),
  removeButton: $('#remove-fridge-photo'),
  stateKey: 'fridgeImage',
  status: '#fridge-status',
});

$('#analyze-plate').addEventListener('click', analyzePlate);
$('#get-fridge-meals').addEventListener('click', getFridgeMeals);
$('#save-goals').addEventListener('click', () => {
  const calories = Number($('#calorie-goal').value);
  const protein = Number($('#protein-goal').value);
  if (!Number.isFinite(calories) || calories < 500 || !Number.isFinite(protein) || protein < 10) {
    setStatus('#goal-status', 'Please write a daily goal of at least 500 calories and 10g protein.', true);
    return;
  }
  localStorage.setItem(GOALS_KEY, JSON.stringify({ calories, protein }));
  renderHistory();
  setStatus('#goal-status', 'Goals saved on this phone or browser.');
});

renderHistory();
