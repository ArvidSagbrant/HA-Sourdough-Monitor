// Copyright 2026 Arvid Sagbrant
// SPDX-License-Identifier: Apache-2.0

import { $, setv, text, msg, api, post } from './ui-common.js';

const img = $('preview');
const stage = $('stage');
const box = $('roi');
const viewport = $('viewport');
const roiFields = {roi_x_pct: 'x', roi_y_pct: 'y', roi_width_pct: 'w', roi_height_pct: 'h'};
const detectionFields = {
  blur_kernel: 'blurVal', sobel_kernel: 'sobelVal', row_smoothing: 'smoothVal',
  search_top_pct: 'topVal', search_bottom_pct: 'bottomVal', max_jump_pct: 'jumpVal',
  polarity: null, candidate_count: 'candidateVal',
};
const cameraButtons = ['saveRoi', 'reset', 'saveDetection', 'resetDetection'];
const pointers = new Map();
let cameraReady = false;
let cameraLoading = false;
let cameraWriting = false;
let previewMode = 'raw';
let previewRequest = null;
let previewTimer;
let imageUrl;
let zoom = 1;
let panX = 0;
let panY = 0;
let roiDrag;
let panDrag;
let pinch;

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const roiValues = () => Object.fromEntries(
  Object.entries(roiFields).map(([key, id]) => [key, $(id).valueAsNumber]),
);
const detectionValues = () => Object.fromEntries(
  Object.keys(detectionFields).map(key => [key, $(key).value]),
);

function renderRoi() {
  const values = roiValues();
  box.classList.remove('annotated');
  Object.values(values).forEach((value, i) => {
    const property = ['left', 'top', 'width', 'height'][i];
    box.style[property] = Number.isFinite(value) ? `${value}%` : '';
  });
}

function syncRoi(values) {
  for (const [key, id] of Object.entries(roiFields)) setv(id, Math.round(values[key]));
  renderRoi();
}

function renderDetectionLabels() {
  for (const [key, label] of Object.entries(detectionFields)) {
    if (!label) continue;
    const value = $(key).value;
    const formatted = key === 'max_jump_pct' && value === '0' ? 'Av' : value + (key.endsWith('_pct') ? ' %' : '');
    text(label, formatted);
  }
}

function syncDetection(values) {
  for (const key of Object.keys(detectionFields)) setv(key, values[key]);
  renderDetectionLabels();
}

function applyZoom() {
  panX = clamp(panX, Math.min(0, viewport.clientWidth - stage.offsetWidth * zoom), 0);
  panY = clamp(panY, Math.min(0, viewport.clientHeight - stage.offsetHeight * zoom), 0);
  stage.style.setProperty('--roi-border', `${3 / zoom}px`);
  stage.style.setProperty('--roi-handle-border', `${2 / zoom}px`);
  stage.style.setProperty('--roi-handle-size', `${18 / zoom}px`);
  stage.style.setProperty('--roi-handle-offset', `${-10 / zoom}px`);
  stage.style.transform = `translate(${panX}px,${panY}px) scale(${zoom})`;
  text('zoomLevel', `${Math.round(zoom * 100)} %`);
}

function zoomAt(next, x = viewport.clientWidth / 2, y = viewport.clientHeight / 2) {
  next = clamp(next, 1, 8);
  const factor = next / zoom;
  panX = x - (x - panX) * factor;
  panY = y - (y - panY) * factor;
  zoom = next;
  applyZoom();
}

async function loadCamera() {
  if (cameraReady || cameraLoading) return;
  cameraLoading = true;
  for (const id of cameraButtons) $(id).disabled = true;
  msg('status', 'Hämtar kamerainställningar…');
  try {
    const [config, detection] = await Promise.all([api('api/config'), api('api/detection')]);
    text('source', config.camera_source || '');
    syncRoi(config);
    syncDetection(detection);
    cameraReady = true;
  } catch (error) {
    msg('status', `Kunde inte hämta kamerainställningar. ${error.message}`, 'err');
  } finally {
    cameraLoading = false;
    for (const id of cameraButtons) $(id).disabled = !cameraReady;
  }
}

async function showPreview(mode) {
  clearTimeout(previewTimer);
  if (!cameraReady) await loadCamera();
  if (!cameraReady || $('camera').hidden) return;
  previewMode = mode;
  previewRequest?.abort();
  const controller = new AbortController();
  previewRequest = controller;
  const testing = mode === 'detection';
  const params = new URLSearchParams(testing ? {...detectionValues(), ...roiValues()} : {});
  const url = `api/${testing ? 'detection-preview' : 'preview'}.jpg?${params}`;
  msg('status', testing ? 'Testar detektion…' : 'Hämtar råbild…');
  let nextUrl;
  try {
    const response = await fetch(url, {signal: controller.signal, cache: 'no-store'});
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error || (testing ? 'Kunde inte testa detektionen.' : 'Kunde inte hämta råbilden.'));
    }
    nextUrl = URL.createObjectURL(await response.blob());
    const decoded = new Image();
    decoded.src = nextUrl;
    await decoded.decode();
    if (controller.signal.aborted) return;
    if (imageUrl) URL.revokeObjectURL(imageUrl);
    imageUrl = nextUrl;
    nextUrl = undefined;
    img.src = imageUrl;
    box.classList.remove('hidden');
    box.classList.toggle('annotated', testing);
    msg('status', testing ? 'Testresultat' : `Råbild · ${decoded.naturalWidth} × ${decoded.naturalHeight}`, 'ok');
  } catch (error) {
    if (!controller.signal.aborted) msg('status', error.message, 'err');
  } finally {
    if (nextUrl) URL.revokeObjectURL(nextUrl);
    if (previewRequest === controller) previewRequest = null;
  }
}

function scheduleDetection() {
  previewRequest?.abort();
  clearTimeout(previewTimer);
  previewTimer = setTimeout(() => showPreview('detection'), 240);
}

async function saveCalibration(status, action) {
  if (cameraWriting || !cameraReady) return;
  cameraWriting = true;
  for (const id of cameraButtons) $(id).disabled = true;
  msg(status, 'Sparar…');
  try {
    await action();
  } catch (error) {
    msg(status, error.message, 'err');
  } finally {
    cameraWriting = false;
    for (const id of cameraButtons) $(id).disabled = false;
  }
}

$('testDetection').onclick = () => showPreview('detection');
$('refresh').onclick = () => showPreview('raw');
$('zoomIn').onclick = () => zoomAt(zoom * 1.25);
$('zoomOut').onclick = () => zoomAt(zoom / 1.25);
$('zoomReset').onclick = () => {
  zoom = 1;
  panX = panY = 0;
  applyZoom();
};
img.addEventListener('load', applyZoom);
window.addEventListener('resize', applyZoom);
setInterval(() => {
  if (!$('camera').hidden && $('auto').checked && !previewRequest && !roiDrag) showPreview(previewMode);
}, 5000);

$('saveRoi').onclick = () => saveCalibration('roiStatus', async () => {
  const draft = roiValues();
  const saved = await post('api/roi', draft);
  if (JSON.stringify(roiValues()) === JSON.stringify(draft)) syncRoi(saved);
  msg('roiStatus', 'Bildområdet är sparat.', 'ok');
  if (previewMode === 'detection') scheduleDetection();
});
$('reset').onclick = () => saveCalibration('roiStatus', async () => {
  syncRoi(await api('api/roi', {method: 'DELETE'}));
  msg('roiStatus', 'Bildområdet är återställt.', 'ok');
  if (previewMode === 'detection') scheduleDetection();
});
$('saveDetection').onclick = () => saveCalibration('dstatus', async () => {
  const draft = detectionValues();
  const saved = await post('api/detection', draft);
  if (JSON.stringify(detectionValues()) === JSON.stringify(draft)) syncDetection(saved);
  msg('dstatus', 'Inställningarna är sparade och används av övervakningen.', 'ok');
  scheduleDetection();
});
$('resetDetection').onclick = () => saveCalibration('dstatus', async () => {
  syncDetection(await api('api/detection', {method: 'DELETE'}));
  msg('dstatus', 'Standardvärdena är återställda.', 'ok');
  scheduleDetection();
});

for (const id of Object.values(roiFields)) {
  $(id).oninput = () => {
    renderRoi();
    if (previewMode === 'detection') scheduleDetection();
  };
}
for (const id of Object.keys(detectionFields)) {
  $(id).oninput = () => {
    renderDetectionLabels();
    scheduleDetection();
  };
}

box.addEventListener('pointerdown', event => {
  if (roiDrag) return;
  event.preventDefault();
  event.stopPropagation();
  box.setPointerCapture(event.pointerId);
  const corner = ['nw', 'ne', 'sw', 'se'].find(side => event.target.classList.contains(side));
  const rect = stage.getBoundingClientRect();
  roiDrag = {id: event.pointerId, x: event.clientX, y: event.clientY, rect, corner, values: roiValues()};
  if (previewMode === 'detection') {
    previewRequest?.abort();
    clearTimeout(previewTimer);
  }
});
box.addEventListener('pointermove', event => {
  if (roiDrag?.id !== event.pointerId) return;
  const {x, y, rect, corner, values} = roiDrag;
  const dx = (event.clientX - x) / rect.width * 100;
  const dy = (event.clientY - y) / rect.height * 100;
  let {roi_x_pct: left, roi_y_pct: top, roi_width_pct: width, roi_height_pct: height} = values;
  if (!corner) {
    left = clamp(left + dx, 0, 100 - width);
    top = clamp(top + dy, 0, 100 - height);
  } else {
    const right = left + width;
    const bottom = top + height;
    if (corner.includes('w')) left = clamp(left + dx, 0, right - 5);
    if (corner.includes('n')) top = clamp(top + dy, 0, bottom - 5);
    width = corner.includes('e') ? clamp(right + dx, left + 5, 100) - left : right - left;
    height = corner.includes('s') ? clamp(bottom + dy, top + 5, 100) - top : bottom - top;
  }
  syncRoi({roi_x_pct: left, roi_y_pct: top, roi_width_pct: width, roi_height_pct: height});
});
function endRoiDrag(event) {
  if (roiDrag?.id !== event.pointerId) return;
  roiDrag = null;
  if (previewMode === 'detection') scheduleDetection();
}
box.addEventListener('pointerup', endRoiDrag);
box.addEventListener('pointercancel', endRoiDrag);
box.addEventListener('lostpointercapture', endRoiDrag);

viewport.addEventListener('wheel', event => {
  event.preventDefault();
  const rect = viewport.getBoundingClientRect();
  zoomAt(zoom * (event.deltaY < 0 ? 1.2 : 1 / 1.2), event.clientX - rect.left, event.clientY - rect.top);
}, {passive: false});

function touchGeometry() {
  const [first, second] = pointers.values();
  const rect = viewport.getBoundingClientRect();
  return {
    x: (first.x + second.x) / 2 - rect.left,
    y: (first.y + second.y) / 2 - rect.top,
    distance: Math.hypot(first.x - second.x, first.y - second.y),
  };
}
viewport.addEventListener('pointerdown', event => {
  if (event.target.closest('.roi') || pointers.size >= 2) return;
  event.preventDefault();
  viewport.setPointerCapture(event.pointerId);
  pointers.set(event.pointerId, {x: event.clientX, y: event.clientY});
  if (pointers.size === 1) {
    panDrag = {x: event.clientX, y: event.clientY, panX, panY};
    viewport.classList.add('panning');
  } else {
    const {x, y, distance} = touchGeometry();
    pinch = {distance, zoom, contentX: (x - panX) / zoom, contentY: (y - panY) / zoom};
  }
});
viewport.addEventListener('pointermove', event => {
  if (!pointers.has(event.pointerId)) return;
  pointers.set(event.pointerId, {x: event.clientX, y: event.clientY});
  if (pinch) {
    const {x, y, distance} = touchGeometry();
    zoom = clamp(pinch.zoom * distance / Math.max(1, pinch.distance), 1, 8);
    panX = x - pinch.contentX * zoom;
    panY = y - pinch.contentY * zoom;
  } else {
    panX = panDrag.panX + event.clientX - panDrag.x;
    panY = panDrag.panY + event.clientY - panDrag.y;
  }
  applyZoom();
});
function endPan(event) {
  if (!pointers.delete(event.pointerId)) return;
  if (pointers.size < 2) pinch = null;
  if (pointers.size === 1) {
    const [point] = pointers.values();
    panDrag = {...point, panX, panY};
  } else {
    panDrag = null;
    viewport.classList.remove('panning');
  }
}
viewport.addEventListener('pointerup', endPan);
viewport.addEventListener('pointercancel', endPan);
viewport.addEventListener('lostpointercapture', endPan);

export function setCameraVisible(visible) {
  if (visible) {
    if (!imageUrl) showPreview(previewMode);
    else applyZoom();
  } else {
    clearTimeout(previewTimer);
    previewRequest?.abort();
  }
}
