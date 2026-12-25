'use strict';

const DEFAULTS = { baseUrl: 'http://127.0.0.1:8765', token: '', autoSpeak: false };

async function getSettings() {
  const stored = await chrome.storage.local.get(DEFAULTS);
  return {
    baseUrl: String(stored.baseUrl || DEFAULTS.baseUrl).trim().replace(/\/+$/, ''),
    token: String(stored.token || ''),
    autoSpeak: Boolean(stored.autoSpeak),
  };
}

function u8ToBase64(bytes) {
  let binary = '';
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  }
  return btoa(binary);
}

function base64ToU8(b64) {
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
  return out;
}

async function apiRaw(path, options = {}) {
  const { baseUrl, token } = await getSettings();
  if (!token) {
    return { ok: false, status: 0, error: 'No API token configured. Open the extension options and paste the token from IBI → Settings → Browser extension & API.' };
  }
  const headers = { 'X-IBI-Token': token };
  let body;
  if (options.raw !== undefined) {
    body = options.raw;
    headers['Content-Type'] = options.contentType || 'application/octet-stream';
  } else if (options.json !== undefined) {
    body = JSON.stringify(options.json);
    headers['Content-Type'] = 'application/json';
  }
  let res;
  try {
    res = await fetch(baseUrl + path, { method: options.method || 'GET', headers, body });
  } catch (err) {
    return { ok: false, status: 0, error: `Could not reach IBI at ${baseUrl}. Is \`ibi serve\` running?` };
  }
  return { ok: true, res };
}

async function apiJson(path, options = {}) {
  const out = await apiRaw(path, options);
  if (!out.ok) return out;
  let data = null;
  try { data = await out.res.json(); } catch (err) { data = null; }
  if (!out.res.ok) {
    return { ok: false, status: out.res.status, error: (data && data.error) || `Request failed (HTTP ${out.res.status}).` };
  }
  return { ok: true, data };
}

async function extractPage(tabId, mode) {
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: ['content.js'] });
  } catch (err) {
    // Already injected or restricted page; the message below will report the real problem.
  }
  try {
    return await chrome.tabs.sendMessage(tabId, { type: 'ibi.extract', mode: mode || 'page' });
  } catch (err) {
    return { ok: false, error: 'This page cannot be read (browser internal pages and the Web Store are off-limits).' };
  }
}

async function handleMessage(msg, sender) {
  switch (msg && msg.type) {
    case 'ibi.status': {
      return apiJson('/api/status');
    }
    case 'ibi.ask': {
      const body = { text: String(msg.text || '') };
      if (msg.conversationId) body.conversation_id = msg.conversationId;
      return apiJson('/api/chat', { method: 'POST', json: body });
    }
    case 'ibi.taskAction': {
      const id = encodeURIComponent(String(msg.taskId || ''));
      const action = msg.action === 'deny' ? 'deny' : 'approve';
      const body = action === 'deny' ? { reason: 'Denied from the browser extension.' } : {};
      return apiJson(`/api/tasks/${id}/${action}`, { method: 'POST', json: body });
    }
    case 'ibi.tasks': {
      return apiJson('/api/tasks?limit=20');
    }
    case 'ibi.transcribe': {
      const bytes = base64ToU8(String(msg.audioBase64 || ''));
      const out = await apiJson('/api/speech/transcribe', {
        method: 'POST',
        raw: bytes,
        contentType: msg.mime || 'audio/webm',
      });
      return out;
    }
    case 'ibi.tts': {
      const out = await apiRaw('/api/speech/tts', { method: 'POST', json: { text: String(msg.text || '') } });
      if (!out.ok) return out;
      if (!out.res.ok) {
        let detail = `Speech failed (HTTP ${out.res.status}).`;
        try { detail = (await out.res.json()).error || detail; } catch (err) { /* ignore */ }
        return { ok: false, status: out.res.status, error: detail };
      }
      const buf = await out.res.arrayBuffer();
      return { ok: true, data: { audioBase64: u8ToBase64(new Uint8Array(buf)) } };
    }
    case 'ibi.page': {
      const tabId = sender && sender.tab && sender.tab.id;
      if (!tabId) return { ok: false, error: 'No active tab.' };
      return extractPage(tabId, msg.mode || 'page');
    }
    case 'ibi.options': {
      return { ok: true, data: await getSettings() };
    }
    default:
      return { ok: false, error: `Unknown message: ${msg && msg.type}` };
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  handleMessage(msg, sender)
    .then((result) => sendResponse(result))
    .catch((err) => sendResponse({ ok: false, error: String((err && err.message) || err) }));
  return true;
});

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: 'ibi-ask-selection',
      title: 'Ask IBI about "%s"',
      contexts: ['selection'],
    });
  });
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== 'ibi-ask-selection' || !tab) return;
  const selection = String(info.selectionText || '').trim().slice(0, 4000);
  if (!selection) return;
  await chrome.storage.session.set({
    pendingAsk: {
      text: `Explain this selected text from a page I'm reading:\n\n"${selection}"`,
      pageUrl: tab.url || '',
      pageTitle: tab.title || '',
    },
  });
  try {
    await chrome.action.openPopup();
  } catch (err) {
    // Older browsers cannot open the popup programmatically; the question stays queued
    // and is sent the next time the user opens the popup.
  }
});
