'use strict';

const $ = (sel) => document.querySelector(sel);
const DEFAULTS = { baseUrl: 'http://127.0.0.1:8765', token: '', autoSpeak: false };

function normalizeBaseUrl(raw) {
  let value = String(raw || '').trim().replace(/\/+$/, '');
  if (!value) value = DEFAULTS.baseUrl;
  return value;
}

function isLocalUrl(value) {
  try {
    const url = new URL(value);
    if (url.protocol !== 'http:') return false;
    return url.hostname === '127.0.0.1' || url.hostname === 'localhost' || url.hostname === '[::1]' || url.hostname === '::1';
  } catch (err) {
    return false;
  }
}

function showResult(text, kind) {
  const box = $('#result');
  box.textContent = text;
  box.className = `result${kind ? ` ${kind}` : ''}`;
}

async function load() {
  const stored = await chrome.storage.local.get(DEFAULTS);
  $('#base-url').value = stored.baseUrl || DEFAULTS.baseUrl;
  $('#token').value = stored.token || '';
  $('#auto-speak').checked = Boolean(stored.autoSpeak);
}

async function save(event) {
  if (event) event.preventDefault();
  const baseUrl = normalizeBaseUrl($('#base-url').value);
  if (!isLocalUrl(baseUrl)) {
    showResult('The server URL must be http://127.0.0.1:<port> or http://localhost:<port>.', 'err');
    return false;
  }
  const token = $('#token').value.trim();
  if (!token) {
    showResult('Paste the API token from IBI → Settings → Browser extension & API.', 'err');
    return false;
  }
  await chrome.storage.local.set({ baseUrl, token, autoSpeak: $('#auto-speak').checked });
  $('#base-url').value = baseUrl;
  showResult('Saved.', 'ok');
  return true;
}

async function test() {
  if (!(await save())) return;
  showResult('Checking…', '');
  try {
    const r = await chrome.runtime.sendMessage({ type: 'ibi.status' });
    if (r && r.ok) {
      const model = r.data && r.data.model ? r.data.model : {};
      const parts = [`Connected to IBI ${r.data.version || ''}`.trim()];
      if (model.model) parts.push(`model ${model.provider}/${model.model}${model.llm_available ? '' : ' (offline)'}`);
      showResult(parts.join(' — '), 'ok');
    } else {
      showResult((r && r.error) || 'Could not reach the IBI server.', 'err');
    }
  } catch (err) {
    showResult(String((err && err.message) || err), 'err');
  }
}

document.addEventListener('DOMContentLoaded', async () => {
  await load();
  $('#form').addEventListener('submit', save);
  $('#test').addEventListener('click', test);
});
