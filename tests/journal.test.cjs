// Copyright 2026 Arvid Sagbrant
// SPDX-License-Identifier: Apache-2.0

const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {after, before, test} = require('node:test');
const {chromium} = require('playwright');

const ui = readFileSync(join(__dirname, '../sourdough_monitor/ui.html'), 'utf8');
const origin = 'http://sourdough.test';
const time = '2026-03-19T13:15:00+01:00';
const image = '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"><rect width="640" height="480" fill="#654"/></svg>';
let browser;

before(async () => {
  browser = await chromium.launch();
});
after(() => browser?.close());

function makeBake(id, name, notes) {
  return {
    id, name, notes, status: 'active', recipe: {}, process: {}, result: {}, media: {},
    stage: {key: 'planning', label: 'Planering', changed_at: time}, stage_history: [],
  };
}

async function setup(t, intercept = async () => false, viewport = {width: 800, height: 900}) {
  const page = await browser.newPage({viewport});
  t.after(() => page.close());
  const bakes = {
    active: makeBake('active', 'Pågående bak', 'Sparad anteckning'),
    older: makeBake('older', 'Tidigare bak', 'Tidigare anteckning'),
    third: makeBake('third', 'Ett tredje bak', 'Tredje anteckning'),
  };
  const writes = [];
  await page.route(`${origin}/**`, async route => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    if (await intercept(route, url, method, bakes)) return;
    if (url.pathname === '/') return route.fulfill({contentType: 'text/html', body: ui});
    if (/^\/ui(?:-common|-journal|-camera|-calculators|-forecast)?\.js$/.test(url.pathname)) {
      return route.fulfill({contentType: 'text/javascript', path: join(__dirname, '../sourdough_monitor', url.pathname.slice(1))});
    }
    if (url.pathname === '/api/config') return route.fulfill({json: {
      active_bake_id: 'active', camera_source: 'snapshot',
      roi_x_pct: 30, roi_y_pct: 10, roi_width_pct: 40, roi_height_pct: 85,
    }});
    if (url.pathname === '/api/bakes') return route.fulfill({json: Object.values(bakes)});
    if (url.pathname === '/api/detection') return route.fulfill({json: {
      blur_kernel: 7, sobel_kernel: 3, row_smoothing: 9, search_top_pct: 5,
      search_bottom_pct: 95, max_jump_pct: 8, polarity: 'both', candidate_count: 4,
    }});
    if (url.pathname === '/api/preview.jpg') return route.fulfill({contentType: 'image/svg+xml', body: image});
    const [, id, phase] = /^\/api\/bakes\/([^/]+)(?:\/phase\/([^/]+))?$/.exec(url.pathname) || [];
    const bake = bakes[id];
    if (!bake) return route.fulfill({status: 404});
    if (method === 'POST' && phase === 'starter_used') {
      bake.stage = {key: phase, label: 'Degblandning', changed_at: time};
      bake.stage_history.push(bake.stage);
    }
    if (method === 'PATCH') {
      const changes = route.request().postDataJSON();
      writes.push({id, changes});
      Object.assign(bake, changes);
    }
    return route.fulfill({json: bake});
  });
  await page.goto(origin);
  await page.getByRole('heading', {name: 'Pågående bak'}).waitFor();
  return {page, bakes, writes};
}

test('recording a phase preserves unsaved journal fields', async t => {
  const {page, bakes, writes} = await setup(t, undefined, {width: 390, height: 844});
  const phase = page.getByRole('button', {name: 'Registrera degblandning'});
  assert.ok((await phase.boundingBox()).y < 844);
  await page.getByText('Resultat', {exact: true}).click();
  await page.getByLabel('Anteckningar').fill('Osparat utkast');
  await phase.click();
  await page.getByText('Degblandning sparad', {exact: false}).waitFor();
  assert.equal(await page.getByLabel('Anteckningar').inputValue(), 'Osparat utkast');
  assert.equal(bakes.active.notes, 'Sparad anteckning');
  await page.getByRole('button', {name: 'Spara ändringar'}).click();
  await page.getByText('Ändringarna är sparade.').waitFor();
  assert.deepEqual(writes, [{id: 'active', changes: {notes: 'Osparat utkast'}}]);
});

test('a late response cannot replace the form or send a save to a different bake', async t => {
  let releaseOlder;
  const olderPending = new Promise(resolve => { releaseOlder = resolve; });
  const {page, bakes, writes} = await setup(t, async (route, url, method, records) => {
    if (url.pathname !== '/api/bakes/older' || method !== 'GET') return false;
    await olderPending;
    await route.fulfill({json: records.older});
    return true;
  });
  await page.getByRole('button', {name: /Tidigare bak/}).click();
  await page.getByRole('button', {name: /Ett tredje bak/}).click();
  await page.getByRole('heading', {name: 'Ett tredje bak'}).waitFor();
  const olderFinished = page.waitForEvent('requestfinished', request => request.url().endsWith('/api/bakes/older'));
  releaseOlder();
  await olderFinished;
  await page.getByText('Resultat', {exact: true}).click();
  assert.equal(await page.locator('#editTitle').textContent(), 'Ett tredje bak');
  assert.equal(await page.getByLabel('Anteckningar').inputValue(), 'Tredje anteckning');
  await page.getByLabel('Anteckningar').fill('Anteckning för tredje baket');
  await page.getByRole('button', {name: 'Spara ändringar'}).click();
  await page.getByText('Ändringarna är sparade.').waitFor();
  assert.deepEqual(writes, [{id: 'third', changes: {notes: 'Anteckning för tredje baket'}}]);
  assert.equal(bakes.older.notes, 'Tidigare anteckning');
});

test('detection preview uses the unsaved ROI without a write request', async t => {
  const requests = [];
  const {page} = await setup(t, async (route, url, method) => {
    if (url.pathname === '/api/roi') requests.push({method});
    if (url.pathname !== '/api/detection-preview.jpg') return false;
    requests.push({method, x: url.searchParams.get('roi_x_pct'), width: url.searchParams.get('roi_width_pct')});
    await route.fulfill({contentType: 'image/svg+xml', body: image});
    return true;
  });
  await page.getByRole('button', {name: 'Kamera & detektion'}).click();
  await page.getByText('Råbild · 640 × 480').waitFor();
  await page.getByText('Justera bildområdet med siffror').click();
  await page.getByLabel('X %', {exact: true}).fill('20');
  await page.getByRole('button', {name: 'Testa detektion'}).click();
  await page.getByText('Testresultat', {exact: true}).waitFor();
  assert.deepEqual(requests, [{method: 'GET', x: '20', width: '40'}]);
});

test('fermentation forecast displays measurements and accepts preset and custom targets', async t => {
  const targets = [];
  const now = Date.now() / 1000;
  const {page} = await setup(t, async (route, url) => {
    if (url.pathname !== '/api/forecast') return false;
    const target = Number(url.searchParams.get('target'));
    targets.push(target);
    await route.fulfill({json: {
      status: 'ready',
      observed: [{at: now - 1200, rise: 0}, {at: now, rise: 10}],
      projected: [{at: now, rise: 10}, {at: now + 3600, rise: target}],
      target_at: now + 3600,
      reached: false,
    }});
    return true;
  }, {width: 320, height: 800});

  await page.getByRole('button', {name: 'Jäsning', exact: true}).click();
  await page.getByText(/^\+50 % beräknas nås/).waitFor();
  const chart = page.getByRole('img', {name: 'Höjdökning i procent över tid'});
  assert.ok((await chart.boundingBox()).width < 320);
  assert.ok(await chart.evaluate(canvas => canvas.getContext('2d')
    .getImageData(0, 0, canvas.width, canvas.height).data.some(channel => channel > 0)));
  await page.getByRole('button', {name: 'Fördubbling'}).click();
  await page.getByText(/^\+100 % beräknas nås/).waitFor();
  await page.getByLabel('Jäsmål (% ökning)').fill('75');
  await page.getByRole('button', {name: 'Visa mål'}).click();
  await page.getByText(/^\+75 % beräknas nås/).waitFor();
  assert.deepEqual(targets, [50, 100, 75]);
});
