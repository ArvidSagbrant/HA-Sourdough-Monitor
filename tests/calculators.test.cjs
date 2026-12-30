// Copyright 2026 Arvid Sagbrant
// SPDX-License-Identifier: Apache-2.0

const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {after, before, test} = require('node:test');
const {chromium} = require('playwright');

const ui = readFileSync(join(__dirname, '../sourdough_monitor/ui.html'), 'utf8');
const origin = 'http://sourdough.test';
let browser;

before(async () => {
  browser = await chromium.launch();
});
after(() => browser?.close());

async function setup(t, viewport = {width: 800, height: 900}) {
  const page = await browser.newPage({viewport});
  t.after(() => page.close());
  const writes = [];
  await page.route(`${origin}/**`, async route => {
    const request = route.request();
    const {pathname} = new URL(request.url());
    if (request.method() !== 'GET') writes.push(request.method());
    if (pathname === '/') return route.fulfill({contentType: 'text/html', body: ui});
    if (/^\/ui(?:-common|-journal|-camera|-calculators|-forecast)?\.js$/.test(pathname)) {
      return route.fulfill({contentType: 'text/javascript', path: join(__dirname, '../sourdough_monitor', pathname.slice(1))});
    }
    if (pathname === '/api/config') return route.fulfill({json: {}});
    if (pathname === '/api/bakes') return route.fulfill({json: []});
    return route.fulfill({status: 404});
  });
  await page.goto(origin);
  return {page, writes};
}

test('dough presets and custom flour blends scale to the requested weight', async t => {
  const {page, writes} = await setup(t, {width: 320, height: 800});
  await page.getByRole('button', {name: 'Kalkylatorer'}).click();
  await page.getByRole('checkbox', {name: 'Avrunda till hela gram'}).uncheck();
  const dough = page.getByRole('region', {name: 'Degkalkylator'});
  const target = dough.getByLabel('Målvikt för degen (g)');
  await dough.getByRole('button', {name: /2 bröd/}).click();
  assert.equal(await target.inputValue(), '1800');
  await target.fill('1770');
  await dough.getByRole('button', {name: 'Lägg till mjöl'}).click();
  await dough.getByLabel('Mjölsort 3').fill('Dinkel');
  await dough.getByLabel('Andel för mjöl 3 (%)').fill('10');
  await dough.getByRole('status').getByText(/summerar till 110 %/).waitFor();
  assert.equal(await dough.getByRole('table').isVisible(), false);
  await dough.getByLabel('Andel för mjöl 1 (%)').fill('70');
  const amount = async name => dough.getByRole('row', {name}).getByRole('cell').first().textContent();
  assert.equal(await amount(/Vetemjöl/), '630');
  assert.equal(await amount(/Rågmjöl/), '180');
  assert.equal(await amount(/Dinkel/), '90');
  assert.equal(await amount(/Tillsatt vatten/), '650');
  await dough.getByLabel('Surdegens hydrering (%)').fill('50');
  assert.equal(await amount(/Tillsatt vatten/), '683,33');
  await dough.getByRole('button', {name: 'Beräkna matning för den här mängden'}).click();
  const starter = page.getByRole('region', {name: 'Surdegskalkylator'});
  assert.equal(await starter.getByLabel('Målvikt för surdegen (g)').inputValue(), '200');
  assert.equal(await starter.getByRole('row', {name: /Befintlig surdeg/}).getByRole('cell').textContent(), '40');
  await page.getByRole('button', {name: 'Bakjournal', exact: true}).click();
  await page.getByRole('button', {name: 'Nytt bak'}).waitFor();
  await page.getByRole('button', {name: 'Kalkylatorer'}).click();
  assert.equal(await dough.getByLabel('Mjölsort 3').inputValue(), 'Dinkel');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  assert.deepEqual(writes, []);
});

test('dough analysis includes starter flour and water and rejects impossible hydration', async t => {
  const {page} = await setup(t);
  await page.getByRole('button', {name: 'Kalkylatorer'}).click();
  await page.getByRole('checkbox', {name: 'Avrunda till hela gram'}).uncheck();
  const dough = page.getByRole('region', {name: 'Degkalkylator'});
  await dough.getByLabel('Beräkna från').selectOption('grams');
  await dough.getByLabel('Tillsatt vatten (g)').fill('362,5');
  await dough.getByLabel('Surdeg (g)', {exact: true}).fill('125');
  await dough.getByText(/75,56 % hydrering/).waitFor();
  await dough.getByText('Inklusive surdegen: 562,5 g mjöl och 425 g vatten.').waitFor();
  assert.equal(await dough.getByRole('row', {name: /Salt/}).getByRole('cell').last().textContent(), '1,78');
  await dough.getByLabel('Beräkna från').selectOption('target');
  await dough.getByLabel('Hydrering (%)', {exact: true}).fill('5');
  await dough.getByRole('status').getByText(/Surdegen innehåller mer/).waitFor();
  assert.equal(await dough.getByRole('table').isVisible(), false);
  await dough.getByRole('button', {name: 'Ta bort mjöl 2'}).click();
  await dough.getByRole('status').getByText(/summerar till 80 %/).waitFor();
  assert.equal(await dough.getByRole('button', {name: 'Ta bort mjöl 1'}).isDisabled(), true);
});

test('starter feeding scales in both directions and accepts decimal commas', async t => {
  const {page} = await setup(t);
  await page.getByRole('button', {name: 'Kalkylatorer'}).click();
  await page.getByRole('checkbox', {name: 'Avrunda till hela gram'}).uncheck();
  const starter = page.getByRole('region', {name: 'Surdegskalkylator'});
  await starter.getByRole('button', {name: '1:5:5'}).click();
  await starter.getByLabel('Målvikt för surdegen (g)').fill('220');
  const amount = async name => starter.getByRole('row', {name}).getByRole('cell').textContent();
  assert.equal(await amount(/Befintlig surdeg/), '20');
  assert.equal(await amount(/Mjöl att tillsätta/), '100');
  assert.equal(await amount(/Vatten att tillsätta/), '100');
  await starter.getByLabel('Beräkna från').selectOption('available');
  await starter.getByLabel('Befintlig surdeg (g)').fill('12,5');
  await starter.getByLabel('Surdeg (delar)').fill('2');
  await starter.getByLabel('Mjöl (delar)').fill('3');
  await starter.getByText('62,5 g matad surdeg').waitFor();
  assert.equal(await amount(/Befintlig surdeg/), '12,5');
  assert.equal(await amount(/Mjöl att tillsätta/), '18,75');
  assert.equal(await amount(/Vatten att tillsätta/), '31,25');
  await starter.getByLabel('Surdeg (delar)').fill('0');
  assert.equal(await starter.getByRole('table').isVisible(), false);
});

test('stiff starter presets account for the hydration of the existing starter', async t => {
  const {page} = await setup(t);
  await page.getByRole('button', {name: 'Kalkylatorer'}).click();
  const starter = page.getByRole('region', {name: 'Surdegskalkylator'});
  const presets = starter.getByRole('group', {name: 'Fast surdeg (stiff starter)'});
  await presets.getByRole('button', {name: '1:2:1', exact: true}).click();
  const amount = async name => starter.getByRole('row', {name}).getByRole('cell').textContent();
  assert.equal(await amount(/Befintlig surdeg/), '30');
  assert.equal(await amount(/Mjöl att tillsätta/), '60');
  assert.equal(await amount(/Vatten att tillsätta/), '30');
  await starter.getByText('Hydrering efter matning: 60 %').waitFor();
  await starter.getByLabel('Befintlig surdegs hydrering (%)').fill('50');
  await starter.getByText('Hydrering efter matning: 50 %').waitFor();
  await starter.getByLabel('Beräkna från').selectOption('available');
  await starter.getByLabel('Befintlig surdeg (g)').fill('10');
  await presets.getByRole('button', {name: '1:4:2', exact: true}).click();
  await starter.getByText('70 g matad surdeg').waitFor();
  await starter.getByText('Hydrering efter matning: 50 %').waitFor();
  await presets.getByRole('button', {name: '1:5:3', exact: true}).click();
  await starter.getByText('90 g matad surdeg').waitFor();
  await starter.getByText('Hydrering efter matning: 58,82 %').waitFor();
});

test('whole-gram rounding reports the sum of ingredient weights and transfers the rounded starter amount', async t => {
  const {page} = await setup(t);
  await page.getByRole('button', {name: 'Kalkylatorer'}).click();
  const rounding = page.getByRole('checkbox', {name: 'Avrunda till hela gram'});
  const dough = page.getByRole('region', {name: 'Degkalkylator'});
  const starter = page.getByRole('region', {name: 'Surdegskalkylator'});
  assert.equal(await rounding.isChecked(), true);
  await dough.getByText('901 g deg · 75 % hydrering').waitFor();
  assert.equal(await dough.getByRole('row', {name: /^Surdeg /}).getByRole('cell').first().textContent(), '102');
  await dough.getByRole('button', {name: 'Beräkna matning för den här mängden'}).click();
  const target = starter.getByLabel('Målvikt för surdegen (g)');
  assert.equal(await target.inputValue(), '102');
  await target.fill('101');
  await starter.getByText('100 g matad surdeg').waitFor();
  assert.equal(await starter.getByRole('row', {name: /Mjöl att tillsätta/}).getByRole('cell').textContent(), '40');
  await rounding.uncheck();
  await dough.getByText('900 g deg · 75 % hydrering').waitFor();
  await starter.getByText('101 g matad surdeg').waitFor();
  assert.equal(await starter.getByRole('row', {name: /Mjöl att tillsätta/}).getByRole('cell').textContent(), '40,4');
});
