// Copyright 2026 Arvid Sagbrant
// SPDX-License-Identifier: Apache-2.0

import { $, show, setv, text, msg } from './ui-common.js';

const calcFormat = new Intl.NumberFormat('sv-SE', {maximumFractionDigits: 2});
const calcNumber = value => value > 0 && value < 0.01 ? '< 0,01' : calcFormat.format(value);
const roundCalcGrams = $('roundCalcGrams');
const weighGrams = grams => roundCalcGrams.checked ? Math.round(grams) : grams;

function weighTotal(total, amounts) {
  return roundCalcGrams.checked ? amounts.reduce((sum, grams) => sum + weighGrams(grams), 0) : total;
}

function decimal(input, emptyValue = NaN) {
  const value = input.value.trim().replace(',', '.');
  if (!value) return emptyValue;
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value)) return NaN;
  const number = Number(value);
  return Number.isFinite(number) ? number : NaN;
}

function starterFlourFraction(hydration) {
  return 1 / (1 + hydration / 100);
}

function showCalcResult(statusId, resultId, error = '') {
  text(statusId, error);
  show(statusId, Boolean(error));
  show(resultId, !error);
}

function renderAmounts(id, amounts) {
  const rows = amounts.map(([name, grams, ...numbers]) => {
    const row = document.createElement('tr');
    const heading = document.createElement('th');
    heading.scope = 'row';
    heading.textContent = name;
    row.append(heading);
    row.insertCell().textContent = calcNumber(weighGrams(grams));
    for (const number of numbers) row.insertCell().textContent = calcNumber(number);
    return row;
  });
  $(id).replaceChildren(...rows);
}

const flourList = $('doughFlours');

function updateFlourRows(byWeight) {
  const rows = Array.from(flourList.children);
  for (const [index, row] of rows.entries()) {
    row.querySelector('[data-flour-percent]').hidden = byWeight;
    row.querySelector('[data-flour-grams]').hidden = !byWeight;
    row.querySelector('[data-flour-name]').setAttribute('aria-label', `Mjölsort ${index + 1}`);
    row.querySelector('[data-flour-percent] input').setAttribute('aria-label', `Andel för mjöl ${index + 1} (%)`);
    row.querySelector('[data-flour-grams] input').setAttribute('aria-label', `Vikt för mjöl ${index + 1} (g)`);
    const remove = row.querySelector('[data-remove-flour]');
    remove.disabled = rows.length === 1;
    remove.setAttribute('aria-label', `Ta bort mjöl ${index + 1}`);
  }
}

function addFlour(name = '', share = '', grams = '') {
  const row = $('doughFlourTemplate').content.firstElementChild.cloneNode(true);
  const nameInput = row.querySelector('[data-flour-name]');
  nameInput.value = name;
  row.querySelector('[data-flour-percent] input').value = share;
  row.querySelector('[data-flour-grams] input').value = grams;
  row.querySelector('[data-remove-flour]').onclick = () => {
    const neighbor = row.nextElementSibling || row.previousElementSibling;
    row.remove();
    updateDough();
    neighbor.querySelector('[data-flour-name]').focus();
  };
  flourList.append(row);
  return nameInput;
}

function calculateDough(byWeight, flourAmounts, starterHydration) {
  if (!Number.isFinite(starterHydration)) throw new Error('Ange surdegens hydrering som ett tal från 0 och uppåt.');
  if (!flourAmounts.every(Number.isFinite)) throw new Error('Ange ett giltigt värde från 0 och uppåt för varje mjölsort.');
  const addedFlour = flourAmounts.reduce((sum, amount) => sum + amount, 0);
  const flourFraction = starterFlourFraction(starterHydration);

  if (byWeight) {
    const starter = decimal($('doughStarterGrams'));
    const water = decimal($('doughWaterGrams'));
    const salt = decimal($('doughSaltGrams'));
    if (![starter, water, salt].every(Number.isFinite)) throw new Error('Ange mängden vatten, surdeg och salt i gram.');
    const starterFlour = starter * flourFraction;
    const flour = addedFlour + starterFlour;
    if (!(flour > 0)) throw new Error('Ange en deg som innehåller mjöl.');
    return {flourAmounts, starter, water, salt, flour, starterFlour, total: addedFlour + water + starter + salt};
  }

  const target = decimal($('doughTarget'));
  const hydration = decimal($('doughHydration')) / 100;
  const starterFraction = decimal($('doughStarterPercent')) / 100;
  const saltFraction = decimal($('doughSaltPercent')) / 100;
  if (!(target > 0) || ![hydration, starterFraction, saltFraction].every(Number.isFinite)) {
    throw new Error('Ange en positiv målvikt och giltiga värden för hydrering, surdeg och salt.');
  }
  if (Math.abs(addedFlour - 100) > 1e-8) {
    throw new Error(`Mjölblandningen summerar till ${calcNumber(addedFlour)} %. Justera andelarna till 100 %.`);
  }
  // The target includes all flour and water (including the starter) plus salt.
  const flour = target / (1 + hydration + saltFraction);
  const starter = flour * starterFraction;
  const starterFlour = starter * flourFraction;
  const starterWater = starter - starterFlour;
  const remainingFlour = flour - starterFlour;
  const remainingWater = flour * hydration - starterWater;
  const tolerance = 8 * Number.EPSILON * Math.max(flour, starter);
  if (remainingFlour < -tolerance || remainingWater < -tolerance) {
    throw new Error('Surdegen innehåller mer mjöl eller vatten än receptet tillåter. Justera mängden surdeg eller hydreringen.');
  }
  return {
    flourAmounts: flourAmounts.map(share => share / addedFlour * Math.max(0, remainingFlour)),
    starter, water: Math.max(0, remainingWater), salt: flour * saltFraction, flour, starterFlour, total: target,
  };
}

let doughStarterAmount = 0;

function updateDough() {
  const byWeight = $('doughMode').value === 'grams';
  show('doughTargetFields', !byWeight);
  show('doughGramFields', byWeight);
  show('flourShareHelp', !byWeight);
  updateFlourRows(byWeight);
  const flourRows = Array.from(flourList.children);
  const flourAmounts = flourRows.map(row => decimal(row.querySelector(byWeight ? '[data-flour-grams] input' : '[data-flour-percent] input'), 0));
  try {
    const {flour, flourAmounts: amounts, starter, starterFlour, water, salt, total} =
      calculateDough(byWeight, flourAmounts, decimal($('doughStarterHydration')));
    const totalWater = water + (starter - starterFlour);
    const percent = amount => amount / flour * 100;
    const ingredients = amounts.map((amount, index) => {
      const name = flourRows[index].querySelector('[data-flour-name]').value.trim();
      return [name || `Mjöl ${index + 1}`, amount];
    });
    ingredients.push(['Tillsatt vatten', water], ['Surdeg', starter], ['Salt', salt]);
    const table = ingredients.map(([name, grams]) => [name, grams, percent(grams)]);
    if (![total, flour, totalWater, percent(totalWater), ...table.flatMap(row => row.slice(1))].every(Number.isFinite) || !(flour > 0)) {
      throw new Error('Mängderna är utanför beräkningsområdet.');
    }
    doughStarterAmount = weighGrams(starter);
    const doughWeight = weighTotal(total, ingredients.map(([, grams]) => grams));
    showCalcResult('doughCalcStatus', 'doughResults');
    text('doughSummary', `${calcNumber(doughWeight)} g deg · ${calcNumber(percent(totalWater))} % hydrering`);
    text('doughTotals', `Inklusive surdegen: ${calcNumber(weighGrams(flour))} g mjöl och ${calcNumber(weighGrams(totalWater))} g vatten.`);
    renderAmounts('doughAmounts', table);
    show('useDoughStarter', doughStarterAmount > 0);
  } catch (error) {
    doughStarterAmount = 0;
    showCalcResult('doughCalcStatus', 'doughResults', error.message);
  }
}

const feedPartFields = ['feedStarter', 'feedFlour', 'feedWater'];

function updateStarter() {
  const byAvailable = $('starterCalcMode').value === 'available';
  show('starterTargetField', !byAvailable);
  show('starterAvailableField', byAvailable);
  const weight = decimal($(byAvailable ? 'starterAvailable' : 'starterTarget'));
  const parts = feedPartFields.map(id => decimal($(id)));
  const hydration = decimal($('feedHydration'));
  if (!(weight > 0) || !(parts[0] > 0) || !parts.every(Number.isFinite) || !(parts[1] + parts[2] > 0)) {
    showCalcResult('starterCalcStatus', 'starterResults', 'Ange en positiv vikt samt delar för surdeg och för mjöl eller vatten att tillsätta.');
    return;
  }
  if (!Number.isFinite(hydration)) {
    showCalcResult('starterCalcStatus', 'starterResults', 'Ange den befintliga surdegens hydrering som ett tal från 0 och uppåt.');
    return;
  }
  const divisor = byAvailable ? parts[0] : parts.reduce((sum, part) => sum + part, 0);
  const amounts = parts.map(part => part / divisor * weight);
  const total = byAvailable ? amounts.reduce((sum, amount) => sum + amount, 0) : weight;
  const [starter, flour, water] = amounts;
  const starterFlour = starter * starterFlourFraction(hydration);
  const fedHydration = (water + (starter - starterFlour)) / (flour + starterFlour) * 100;
  if (!(starter > 0) || !Number.isFinite(total) || !Number.isFinite(fedHydration)) {
    showCalcResult('starterCalcStatus', 'starterResults', 'Mängderna är utanför beräkningsområdet.');
    return;
  }
  showCalcResult('starterCalcStatus', 'starterResults');
  text('starterSummary', `${calcNumber(weighTotal(total, amounts))} g matad surdeg`);
  text('fedHydration', `Hydrering efter matning: ${calcNumber(fedHydration)} %`);
  renderAmounts('starterAmounts', ['Befintlig surdeg', 'Mjöl att tillsätta', 'Vatten att tillsätta'].map((name, index) => [name, amounts[index]]));
}

addFlour('Vetemjöl', 80, 400);
addFlour('Rågmjöl', 20, 100);
$('doughCalc').addEventListener('input', updateDough);
$('starterCalc').addEventListener('input', updateStarter);
roundCalcGrams.addEventListener('change', () => {
  updateDough();
  updateStarter();
});
$('addDoughFlour').onclick = () => {
  const input = addFlour();
  updateDough();
  input.focus();
};
for (const button of document.querySelectorAll('[data-dough-weight]')) {
  button.onclick = () => {
    setv('doughTarget', button.dataset.doughWeight);
    updateDough();
  };
}
for (const button of document.querySelectorAll('[data-feed-ratio]')) {
  button.onclick = () => {
    const parts = button.dataset.feedRatio.split(':');
    feedPartFields.forEach((id, index) => setv(id, parts[index]));
    updateStarter();
  };
}
$('useDoughStarter').onclick = () => {
  setv('starterCalcMode', 'target');
  const grams = doughStarterAmount < 0.01 ? doughStarterAmount : Number(doughStarterAmount.toFixed(2));
  setv('starterTarget', String(grams).replace('.', ','));
  updateStarter();
  $('starterTarget').focus();
};
updateDough();
updateStarter();
