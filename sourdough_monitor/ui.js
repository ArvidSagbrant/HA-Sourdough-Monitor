// Copyright 2026 Arvid Sagbrant
// SPDX-License-Identifier: Apache-2.0

import { show } from './ui-common.js';
import { startJournal } from './ui-journal.js';
import { setCameraVisible } from './ui-camera.js';
import { setForecastVisible } from './ui-forecast.js';
import './ui-calculators.js';

for (const tab of document.querySelectorAll('.tab')) {
  tab.onclick = () => {
    const camera = tab.dataset.tab === 'camera';
    for (const button of document.querySelectorAll('.tab')) {
      button.classList.toggle('active', button === tab);
      button.setAttribute('aria-pressed', String(button === tab));
      show(button.dataset.tab, button === tab);
    }
    setCameraVisible(camera);
    setForecastVisible(tab.dataset.tab === 'fermentation');
  };
}

startJournal();
