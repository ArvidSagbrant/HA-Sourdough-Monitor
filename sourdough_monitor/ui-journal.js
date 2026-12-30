// Copyright 2026 Arvid Sagbrant
// SPDX-License-Identifier: Apache-2.0

import { $, show, setv, text, esc, msg, api, sendJson, post } from './ui-common.js';

function date(value) {
  const parsed = value ? new Date(value) : null;
  return parsed && Number.isFinite(parsed.getTime()) ? parsed.toLocaleString('sv-SE', {
    dateStyle: 'short', timeStyle: 'short',
  }) : '–';
}
const temp = value => value == null ? '–' : `${Number(value).toFixed(1)} °C`;
const bakeUrl = (id, suffix = '') => `api/bakes/${encodeURIComponent(id)}${suffix}`;

const phases = [
  ['starter_used', 'Degblandning', 'Registrera degblandning'],
  ['bulk_start', 'Bulkjäsning', 'Starta bulkjäsning'],
  ['bulk_end', 'Formning', 'Avsluta bulkjäsning'],
  ['proof_start', 'Slutjäsning', 'Starta slutjäsning'],
  ['proof_end', 'Redo att baka', 'Avsluta slutjäsning'],
  ['baked', 'Bakad', 'Markera som bakad'],
];

const fieldPaths = {
  name: ['name'],
  wheat: ['recipe', 'flours', 'wheat_g'],
  whole: ['recipe', 'flours', 'wholegrain_g'],
  rye: ['recipe', 'flours', 'rye_g'],
  water: ['recipe', 'water_g'],
  starter: ['recipe', 'starter_g'],
  salt: ['recipe', 'salt_g'],
  doughTemp: ['process', 'dough_temp_c'],
  bulkRise: ['process', 'bulk_rise_percent'],
  coldProof: ['process', 'cold_proof_h'],
  bulkTemp: ['process', 'bulk_temp_c'],
  temperatureSensor: ['process', 'temperature_sensor_entity_id'],
  oven: ['result', 'oven_spring'],
  crumb: ['result', 'crumb'],
  crust: ['result', 'crust'],
  flavour: ['result', 'flavour'],
  notes: ['notes'],
};
const fields = Object.keys(fieldPaths);
const mobileJournal = matchMedia('(max-width: 680px)');
const drafts = new Map();
const phaseDrafts = new Map();
let currentBake = null;
let activeBakeId = null;
let openRequest = 0;
let loadingBake = false;
let writing = false;
let temperatureSensors = [];
let defaultTemperatureSensor = null;
let sensorRequest = 0;

function savedField(bake, id) {
  return String(fieldPaths[id].reduce((value, key) => value?.[key], bake) ?? '');
}

function recordDraft(store, bakeId, key, value, saved) {
  const changes = store.get(bakeId) || {};
  if (value === saved) delete changes[key];
  else changes[key] = value;
  if (Object.keys(changes).length) store.set(bakeId, changes);
  else store.delete(bakeId);
}

window.addEventListener('beforeunload', event => {
  if (!drafts.size && !phaseDrafts.size) return;
  event.preventDefault();
  event.returnValue = '';
});

function localDateTime(value) {
  if (!value) return '';
  const time = new Date(value);
  if (!Number.isFinite(time.getTime())) return '';
  return new Date(time.getTime() - time.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function phaseTime(value) {
  const time = new Date(value);
  if (!value || Number.isNaN(time.getTime())) throw new Error('Välj datum och klockslag.');
  return time.toISOString();
}

function updateControls() {
  $('editor').inert = loadingBake;
  $('editor').setAttribute('aria-busy', String(loadingBake));
  $('newBake').disabled = writing || loadingBake;
  for (const button of document.querySelectorAll('.bake, [data-write]')) {
    button.disabled = writing;
  }
  $('saveBake').disabled = writing || !drafts.has(currentBake?.id);
  $('defaultTemperatureSensor').disabled = writing || !$('temperatureSensor').value;
}

function renderSelection() {
  for (const button of document.querySelectorAll('.bake')) {
    button.setAttribute('aria-current', String(button.dataset.id === currentBake?.id));
    const label = button.querySelector('[data-active]');
    label.hidden = button.dataset.id !== activeBakeId;
  }
  if (!currentBake) return;
  const isActive = currentBake.id === activeBakeId;
  text('activeLabel', isActive ? 'Aktivt bak · tar emot mätningar'
    : activeBakeId ? 'Ett annat bak tar emot mätningar' : 'Inget aktivt bak');
  show('activateBake', !isActive);
}

async function loadBakes() {
  const bakes = await api('api/bakes');
  $('bakes').innerHTML = bakes.map(bake => `
    <button class="bake" data-id="${esc(bake.id)}">
      ${esc(bake.name)}
      <span>${esc(bake.stage?.label || bake.status)} · ${esc(bake.id)}</span>
      <span data-active hidden>Aktivt bak</span>
    </button>
  `).join('') || '<p class="muted">Inga bak ännu.</p>';
  renderSelection();
  updateControls();
}

function refreshBakes() {
  return loadBakes().catch(error => msg('journalStatus', `Kunde inte uppdatera baklistan. ${error.message}`, 'err'));
}

function stageEntry(bake, phase) {
  return bake.stage_history?.find(entry => entry.key === phase);
}

$('phaseList').innerHTML = phases.map(([key, label]) => `
  <details class="phase-row" id="row-${key}">
    <summary>${label} <span class="phase-time muted" id="time-${key}"></span></summary>
    <div class="phase-form">
      <label>Tid för ${label.toLowerCase()}<input type="datetime-local" step="60" id="input-${key}"></label>
      <button data-write data-save-phase="${key}">Spara tid</button>
      <button data-write data-now-phase="${key}">Registrera nu</button>
    </div>
    <p id="feedback-${key}" class="status phase-feedback" role="status"></p>
  </details>
`).join('');

function renderStages() {
  const stage = currentBake.stage;
  text('stageTitle', stage.label);
  text('stageSince', stage.changed_at ? `Sedan ${date(stage.changed_at)}` : '');
  const next = phases[phases.findIndex(([key]) => key === stage.key) + 1];
  show('nextPhase', Boolean(next));
  if (next) {
    $('nextPhase').dataset.phase = next[0];
    text('nextPhase', next[2]);
  }
  for (const [key] of phases) {
    const entry = stageEntry(currentBake, key);
    text(`time-${key}`, entry ? date(entry.changed_at) : '');
    $(`row-${key}`).classList.toggle('current', stage.key === key);
    setv(`input-${key}`, phaseDrafts.get(currentBake.id)?.[key] ?? localDateTime(entry?.changed_at));
  }
}

function renderSensorOptions(value) {
  const options = [new Option('Ingen sensor (manuellt)', '')];
  for (const sensor of temperatureSensors) {
    options.push(new Option(`${sensor.name} · ${temp(sensor.temperature_c)}`, sensor.entity_id));
  }
  if (value && !temperatureSensors.some(sensor => sensor.entity_id === value)) {
    options.push(new Option(value, value));
  }
  $('temperatureSensor').replaceChildren(...options);
  setv('temperatureSensor', value);
}

function renderTemperature() {
  const id = $('temperatureSensor').value;
  const actual = currentBake.temperature;
  const sensor = temperatureSensors.find(sensor => sensor.entity_id === id)
    || (actual?.available && actual.entity_id === id ? actual : null);
  const summary = currentBake.measurement_summary;
  const parts = [];
  if (sensor) parts.push(`${sensor.name} · uppdaterad ${date(sensor.updated_at)}`);
  else if (id) parts.push('Vald sensor har inget tillgängligt värde.');
  if (summary?.temperature_n) {
    parts.push(`${summary.temperature_n} mätningar · snitt ${temp(summary.avg_temperature_c)} · ${temp(summary.min_temperature_c)}–${temp(summary.max_temperature_c)}`);
  }
  text('temperatureReading', id ? temp(sensor?.temperature_c) : '');
  text('temperatureHistory', parts.join(' · '));
  $('defaultTemperatureSensor').checked = Boolean(id) && id === defaultTemperatureSensor;
  show('manualTemperature', !id);
  updateControls();
}

async function refreshSensors() {
  const bake = currentBake;
  const request = ++sensorRequest;
  msg('temperatureSensorStatus', 'Hämtar sensorer…');
  try {
    const sensors = await api('api/temperature-sensors');
    if (bake !== currentBake || request !== sensorRequest) return;
    temperatureSensors = sensors;
    renderSensorOptions($('temperatureSensor').value);
    renderTemperature();
    msg('temperatureSensorStatus', sensors.length ? 'Sensorer uppdaterade' : 'Inga temperatursensorer hittades.');
  } catch (error) {
    if (bake === currentBake && request === sensorRequest) {
      msg('temperatureSensorStatus', `Kunde inte hämta sensorer. ${error.message}`, 'err');
    }
  }
}

function renderRecipeSummary() {
  const flour = Number($('wheat').value) + Number($('whole').value) + Number($('rye').value);
  text('derived', flour ? `Hydrering ${(Number($('water').value) / flour * 100).toFixed(1)} % · Fullkorn ${((Number($('whole').value) + Number($('rye').value)) / flour * 100).toFixed(0)} %` : '');
}

function renderPhotos() {
  const photos = [...(currentBake.media?.photos || [])].sort((a, b) => Number(b.featured) - Number(a.featured));
  $('photos').innerHTML = photos.map(photo => `
    <div class="photo ${photo.featured ? 'featured' : ''}">
      <a href="${esc(photo.url)}" target="_blank" rel="noopener"><img src="${esc(photo.url)}" alt="${esc(photo.caption || photo.filename)}" loading="lazy"></a>
      <div class="photo-info">
        <strong>${photo.featured ? 'Slutbild' : 'Processbild'}</strong>
        <div class="muted">${esc(photo.caption || photo.filename)}</div>
        <div class="actions">
          ${photo.featured ? '' : `<button data-write data-feature-photo="${esc(photo.id)}">Gör till slutbild</button>`}
          <button class="danger" data-write data-delete-photo="${esc(photo.id)}">Ta bort</button>
        </div>
      </div>
    </div>
  `).join('') || '<div class="muted">Inga foton ännu.</div>';
  updateControls();
}

function renderBake() {
  const bake = currentBake;
  const changes = drafts.get(bake.id) || {};
  text('editTitle', bake.name);
  renderSensorOptions(changes.temperatureSensor ?? savedField(bake, 'temperatureSensor'));
  for (const id of fields) setv(id, changes[id] ?? savedField(bake, id));
  renderStages();
  renderTemperature();
  renderRecipeSummary();
  renderPhotos();
  renderSelection();
  const summary = bake.measurement_summary || {};
  const peak = summary.max_growth;
  text('measurements', `${summary.n || 0} mätpunkter${peak == null ? '' : ` · Högsta startertillväxt ${peak.toFixed(1)} %`}`);
  const media = Object.entries(bake.media || {}).filter(([key, value]) => key !== 'photos' && value);
  $('media').replaceChildren(...media.map(([key, value]) => {
    const row = document.createElement('div');
    row.textContent = `${key}: ${value}`;
    return row;
  }));
  setv('photoInput', '');
  setv('photoCaption', '');
  $('photoFeatured').checked = true;
  for (const id of ['nextPhaseStatus', 'bakeActionStatus', 'photoStatus', 'temperatureSensorStatus', ...phases.map(([key]) => `feedback-${key}`)]) msg(id, '');
  msg('jstatus', drafts.has(bake.id) ? 'Osparade ändringar' : '');
  show('editor', true);
}

// Only the most recent request can replace the editor and its write target.
async function openBake(id, focus = false) {
  const request = ++openRequest;
  loadingBake = true;
  msg('journalStatus', 'Hämtar bak…');
  updateControls();
  try {
    const bake = await api(bakeUrl(id));
    if (request !== openRequest) return;
    currentBake = bake;
    renderBake();
    msg('journalStatus', '');
    if (focus && mobileJournal.matches) $('bakeList').open = false;
    return bake;
  } catch (error) {
    if (request === openRequest) msg('journalStatus', `Kunde inte öppna baket. ${error.message}`, 'err');
  } finally {
    if (request === openRequest) {
      loadingBake = false;
      updateControls();
      if (focus && currentBake?.id === id) $('editTitle').focus();
      if ($('processSection').open && currentBake) refreshSensors();
    }
  }
}

async function write(status, action) {
  if (writing || loadingBake) return;
  const bake = currentBake;
  writing = true;
  msg(status, 'Sparar…');
  updateControls();
  try {
    await action(bake);
  } catch (error) {
    msg(status, error.message, 'err');
  } finally {
    writing = false;
    updateControls();
  }
}

function draftPatch(bake, changes) {
  const patch = {};
  for (const [id, value] of Object.entries(changes)) {
    const [section, key, ingredient] = fieldPaths[id];
    const field = $(id);
    if (!field.validity.valid) {
      field.closest('details').open = true;
      field.reportValidity();
      throw new Error('Kontrollera det markerade fältet.');
    }
    const clean = field.type === 'number' ? (value === '' ? null : Number(value)) : value;
    if (!key) patch[section] = clean;
    else if (ingredient) {
      patch.recipe ??= {};
      patch.recipe.flours ??= {...bake.recipe.flours};
      patch.recipe.flours[ingredient] = clean;
    } else {
      patch[section] ??= {};
      patch[section][key] = id === 'temperatureSensor' ? clean || null : clean;
    }
  }
  return patch;
}

$('editor').addEventListener('input', ({target}) => {
  if (!target.matches('[data-field]') || !currentBake) return;
  recordDraft(drafts, currentBake.id, target.id, target.value, savedField(currentBake, target.id));
  msg('jstatus', drafts.has(currentBake.id) ? 'Osparade ändringar' : '');
  if (target.id === 'temperatureSensor') renderTemperature();
  if (fieldPaths[target.id][0] === 'recipe') renderRecipeSummary();
  updateControls();
});

$('bakes').onclick = event => {
  const button = event.target.closest('.bake');
  if (!writing && button && (button.dataset.id !== currentBake?.id || loadingBake)) {
    openBake(button.dataset.id, true);
  }
};

$('newBake').onclick = () => write('journalStatus', async () => {
  const bake = await post('api/bakes', {name: 'Nytt surdegsbröd'});
  activeBakeId = bake.id;
  renderSelection();
  if (await openBake(bake.id, true)) $('recipeSection').open = true;
  await refreshBakes();
});

$('saveBake').onclick = () => write('jstatus', async bake => {
  const changes = drafts.get(bake.id) || {};
  const patch = draftPatch(bake, changes);
  // Keep the submitted values stable until the server confirms the save.
  for (const id of fields) $(id).disabled = true;
  try {
    const updated = await sendJson('PATCH', bakeUrl(bake.id), patch);
    for (const section of ['name', 'recipe', 'process', 'result', 'notes']) bake[section] = updated[section];
    drafts.delete(bake.id);
    for (const id of fields) setv(id, savedField(bake, id));
    text('editTitle', updated.name);
    renderTemperature();
    renderRecipeSummary();
    msg('jstatus', 'Ändringarna är sparade.', 'ok');
    await refreshBakes();
  } finally {
    for (const id of fields) $(id).disabled = false;
  }
});

$('activateBake').onclick = () => write('bakeActionStatus', async bake => {
  const result = await post('api/active-bake', {id: bake.id});
  activeBakeId = result.active_bake_id;
  renderSelection();
  msg('bakeActionStatus', 'Mätningarna kopplas nu till det här baket.', 'ok');
});

$('cloneBake').onclick = () => write('bakeActionStatus', async bake => {
  const copy = await post(bakeUrl(bake.id, '/clone'));
  activeBakeId = copy.id;
  renderSelection();
  if (await openBake(copy.id, true)) $('recipeSection').open = true;
  await refreshBakes();
});

function savePhase(key, status, manual = false) {
  return write(status, async bake => {
    const input = $(`input-${key}`);
    const value = input.value;
    const updated = await post(bakeUrl(bake.id, `/phase/${key}`), manual ? {at: phaseTime(value)} : {});
    bake.stage = updated.stage;
    bake.stage_history = updated.stage_history;
    bake.status = updated.status;
    bake.finished_at = updated.finished_at;
    bake.process = updated.process;
    if (input.value === value) recordDraft(phaseDrafts, bake.id, key, '', '');
    renderStages();
    const label = phases.find(([phase]) => phase === key)[1];
    msg(status, `${label} sparad · ${date(stageEntry(bake, key)?.changed_at)}`, 'ok');
    await refreshBakes();
  });
}

$('nextPhase').onclick = () => savePhase($('nextPhase').dataset.phase, 'nextPhaseStatus');
for (const [key] of phases) {
  $(`input-${key}`).oninput = ({target}) => recordDraft(
    phaseDrafts, currentBake.id, key, target.value, localDateTime(stageEntry(currentBake, key)?.changed_at),
  );
  document.querySelector(`[data-save-phase="${key}"]`).onclick = () => savePhase(key, `feedback-${key}`, true);
  document.querySelector(`[data-now-phase="${key}"]`).onclick = () => savePhase(key, `feedback-${key}`);
}

$('processSection').ontoggle = () => {
  if ($('processSection').open && currentBake) refreshSensors();
};
$('refreshTemperature').onclick = refreshSensors;
$('defaultTemperatureSensor').onchange = () => write('temperatureSensorStatus', async () => {
  try {
    const id = $('defaultTemperatureSensor').checked ? $('temperatureSensor').value : null;
    const result = await post('api/default-temperature-sensor', {id});
    defaultTemperatureSensor = result.default_temperature_sensor_entity_id;
    msg('temperatureSensorStatus', id ? 'Standardsensorn är sparad.' : 'Standardsensorn är borttagen.', 'ok');
  } finally {
    renderTemperature();
  }
});

$('uploadPhoto').onclick = () => write('photoStatus', async bake => {
  const input = $('photoInput');
  const files = [...input.files];
  if (!files.length) throw new Error('Välj ett foto först.');
  const caption = files.length === 1 ? $('photoCaption').value : '';
  const featured = $('photoFeatured').checked;
  const photos = bake.media.photos ??= [];
  let uploaded = 0;
  input.disabled = true;
  try {
    for (const file of files) {
      msg('photoStatus', `Laddar upp ${uploaded + 1} av ${files.length}…`);
      const photo = await api(bakeUrl(bake.id, '/photos'), {
        method: 'POST',
        headers: {
          'Content-Type': file.type || 'application/octet-stream',
          'X-Photo-Filename': encodeURIComponent(file.name),
          'X-Photo-Caption': encodeURIComponent(caption),
          'X-Photo-Featured': String(featured && uploaded === 0),
        },
        body: file,
      });
      if (photo.featured) photos.forEach(item => { item.featured = false; });
      photos.push(photo);
      uploaded++;
    }
    setv('photoCaption', '');
    msg('photoStatus', uploaded === 1 ? 'Fotot är tillagt.' : `${uploaded} foton är tillagda.`, 'ok');
  } catch (error) {
    if (uploaded) $('photoFeatured').checked = false;
    throw new Error(`${uploaded ? `${uploaded} foton hann läggas till. ` : ''}${error.message}`);
  } finally {
    const remaining = new DataTransfer();
    files.slice(uploaded).forEach(file => remaining.items.add(file));
    input.files = remaining.files;
    input.disabled = false;
    renderPhotos();
  }
});

$('photos').onclick = event => {
  const feature = event.target.closest('[data-feature-photo]');
  const remove = event.target.closest('[data-delete-photo]');
  if (!feature && !remove) return;
  if (remove && !confirm('Ta bort fotot permanent?')) return;
  write('photoStatus', async bake => {
    const path = `/photos/${encodeURIComponent(feature?.dataset.featurePhoto || remove.dataset.deletePhoto)}`;
    if (feature) {
      const updated = await post(bakeUrl(bake.id, path + '/featured'));
      bake.media.photos = updated.media.photos;
    } else {
      await api(bakeUrl(bake.id, path), {method: 'DELETE'});
      bake.media.photos = bake.media.photos.filter(photo => photo.id !== remove.dataset.deletePhoto);
    }
    renderPhotos();
    msg('photoStatus', feature ? 'Slutbilden har uppdaterats.' : 'Fotot är borttaget.', 'ok');
  });
};

async function startJournal() {
  $('newBake').disabled = true;
  try {
    const config = await api('api/config');
    activeBakeId = config.active_bake_id;
    defaultTemperatureSensor = config.default_temperature_sensor_entity_id;
    $('bakeList').open = !mobileJournal.matches || !activeBakeId;
    if (activeBakeId) await Promise.all([openBake(activeBakeId), refreshBakes()]);
    else await refreshBakes();
  } catch (error) {
    $('bakeList').open = true;
    msg('journalStatus', `Kunde inte öppna journalen. ${error.message}`, 'err');
  } finally {
    updateControls();
  }
}

export { startJournal };
