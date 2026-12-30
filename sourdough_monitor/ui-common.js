// Copyright 2026 Arvid Sagbrant
// SPDX-License-Identifier: Apache-2.0

const $ = id => document.getElementById(id);
const show = (id, value) => { $(id).hidden = !value; };
const setv = (id, value) => { $(id).value = value ?? ''; };
const text = (id, value) => { $(id).textContent = value; };
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[char]);
function msg(id, value, tone = '') {
  text(id, value);
  $(id).classList.toggle('ok', tone === 'ok');
  $(id).classList.toggle('err', tone === 'err');
}

async function api(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || response.statusText || `HTTP ${response.status}`);
  }
  return response.json();
}

function sendJson(method, url, data) {
  return api(url, {
    method,
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(data),
  });
}

const post = (url, data = {}) => sendJson('POST', url, data);

export { $, show, setv, text, esc, msg, api, sendJson, post };
