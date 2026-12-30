// Copyright 2026 Arvid Sagbrant
// SPDX-License-Identifier: Apache-2.0

import { $, api, show, text } from './ui-common.js';

const canvas = $('forecastCanvas');
const targetInput = $('forecastTarget');
const clock = new Intl.DateTimeFormat('sv-SE', { hour: '2-digit', minute: '2-digit' });
const dateTime = new Intl.DateTimeFormat('sv-SE', { dateStyle: 'medium', timeStyle: 'short' });
const percent = new Intl.NumberFormat('sv-SE', { maximumFractionDigits: 1 });
let target = 50;
let timer;
let request;
let report;

function drawChart() {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height || !report?.observed?.length) return;
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext('2d');
  ctx.scale(scale, scale);
  ctx.font = '12px system-ui, sans-serif';

  const { observed, projected } = report;
  const points = [...observed, ...projected];
  const start = observed[0].at;
  const span = Math.max(60, points.at(-1).at - start);
  const rises = points.map(point => point.rise);
  const low = Math.floor(Math.min(0, ...rises) / 5) * 5;
  const high = Math.max(low + 10, Math.ceil(Math.max(...rises) / 5) * 5);
  const left = 51;
  const right = width - 18;
  const top = 14;
  const bottom = height - 31;
  const x = at => left + (at - start) / span * (right - left);
  const y = rise => bottom - (rise - low) / (high - low) * (bottom - top);

  ctx.fillStyle = '#b7b7b7';
  ctx.strokeStyle = '#414141';
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (let index = 0; index <= 4; index++) {
    const rise = low + (high - low) * index / 4;
    ctx.beginPath();
    ctx.moveTo(left, y(rise));
    ctx.lineTo(right, y(rise));
    ctx.stroke();
    ctx.fillText(`${Math.round(rise)} %`, left - 6, y(rise));
  }
  ctx.textAlign = 'center';
  const ticks = width < 400 ? 2 : 4;
  for (let index = 0; index <= ticks; index++) {
    const at = start + span * index / ticks;
    ctx.fillText(clock.format(at * 1000), x(at), bottom + 16);
  }

  function drawLine(series, color, dash) {
    if (!series.length) return;
    ctx.strokeStyle = ctx.fillStyle = color;
    ctx.lineWidth = 2;
    ctx.setLineDash(dash);
    ctx.beginPath();
    for (const point of series) ctx.lineTo(x(point.at), y(point.rise));
    ctx.stroke();
    const last = series.at(-1);
    ctx.beginPath();
    ctx.arc(x(last.at), y(last.rise), 3, 0, 2 * Math.PI);
    ctx.fill();
  }

  drawLine(observed, '#80d8ff', []);
  drawLine(projected, '#ffc678', [6, 5]);
}

function render(data) {
  report = data;
  const latest = data.observed?.at(-1);
  let status = {
    inactive: 'Starta en övervakningssession i Home Assistant för att se jäsningen här.',
    collecting: 'Samlar mätningar. Prognosen kräver minst fem mätningar över minst 20 minuter.',
    no_rise: 'Mätningarna visar ännu ingen tydlig pågående ökning.',
    stale: 'Väntar på en färsk mätning från kameran.',
    ready: 'Prognosen utgår från den senaste uppmätta tillväxttakten.',
    error: 'Det gick inte att läsa jäsningsprognosen.',
  }[data.status];
  let eta = '';
  if (data.target_at != null) {
    const at = dateTime.format(data.target_at * 1000);
    eta = `+${percent.format(target)} % ${data.reached ? 'uppmätt' : 'beräknas nås'} ${at}`;
  } else if (data.status === 'ready') {
    eta = `Ingen beräknad tid till +${percent.format(target)} % inom prognoshorisonten på 6 timmar.`;
  }
  if (latest) status = `Senast uppmätt ${percent.format(latest.rise)} % sedan startnivån. ${status}`;
  if ($('forecastEta').textContent !== eta) text('forecastEta', eta);
  if ($('forecastStatus').textContent !== status) text('forecastStatus', status);
  show('forecastChart', Boolean(latest));
  show('forecastProjection', Boolean(data.projected?.length));
  drawChart();
}

async function refreshForecast() {
  request?.abort();
  const current = new AbortController();
  request = current;
  try {
    const data = await api(`api/forecast?target=${target}`, { signal: current.signal });
    if (!current.signal.aborted) render(data);
  } catch {
    if (!current.signal.aborted) render({ status: 'error' });
  }
}

function setForecastVisible(visible) {
  clearInterval(timer);
  if (visible) {
    refreshForecast();
    timer = setInterval(refreshForecast, 30_000);
  } else {
    request?.abort();
  }
}

$('forecastForm').addEventListener('submit', event => {
  event.preventDefault();
  target = targetInput.valueAsNumber;
  refreshForecast();
});
for (const button of document.querySelectorAll('[data-forecast-target]')) {
  button.addEventListener('click', () => {
    targetInput.value = button.dataset.forecastTarget;
    $('forecastForm').requestSubmit();
  });
}
new ResizeObserver(drawChart).observe(canvas);

export { setForecastVisible };
