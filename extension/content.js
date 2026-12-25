'use strict';

if (!window.__ibiCompanionLoaded) {
  window.__ibiCompanionLoaded = true;

  const MAX_PAGE_CHARS = 6000;
  const MAX_SELECTION_CHARS = 4000;

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || msg.type !== 'ibi.extract') return;
    try {
      const selection = String(window.getSelection ? window.getSelection().toString() : '').trim();
      const bodyText = document.body ? String(document.body.innerText || '') : '';
      const cleaned = bodyText.replace(/\n{3,}/g, '\n\n').trim();
      sendResponse({
        ok: true,
        title: document.title || '',
        url: location.href,
        selection: selection.slice(0, MAX_SELECTION_CHARS),
        text: cleaned.slice(0, MAX_PAGE_CHARS),
        truncated: cleaned.length > MAX_PAGE_CHARS,
      });
    } catch (err) {
      sendResponse({ ok: false, error: String((err && err.message) || err) });
    }
  });
}
