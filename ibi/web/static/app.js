/* IBI web UI — vanilla JavaScript, no build step, no external dependencies. */
(() => {
  'use strict';

  // ------------------------------------------------------------- constants
  const TOKEN = (document.querySelector('meta[name="ibi-token"]') || {}).content || '';
  const VERSION = (document.querySelector('meta[name="ibi-version"]') || {}).content || '';
  const params = new URLSearchParams(location.search);
  const WIDGET = params.get('widget') === '1';
  const STORE = { theme: 'ibi.theme', speak: 'ibi.speak' };
  const VIEW_TITLES = { chat: 'Chat', documents: 'Documents', reminders: 'Reminders', activity: 'Activity', settings: 'Settings' };
  const CATEGORY_INFO = {
    system: 'Time, system information and screenshots',
    web: 'Web search, page fetching and weather',
    docs: 'Search and index local documents',
    reminders: 'Create, list and complete reminders',
    files_read: 'List, read, search and outline workspace files',
    files_write: 'Create and edit files in the workspace',
    desktop: 'Open apps and URLs, volume, brightness, media keys, typing',
    terminal: 'Run shell commands in the workspace',
    browser: 'Headless browser automation (open, click, type, read pages)',
    mcp: 'Tools provided by external MCP servers',
    plugins: 'Tools provided by enabled plugins',
  };
  const SUGGESTIONS = [
    'What time is it?',
    'Give me a quick system info summary',
    'Remind me in 10 minutes to take a break',
    'Take a screenshot of my screen',
  ];

  // ---------------------------------------------------------------- state
  const state = {
    view: 'chat',
    conversationId: params.get('conversation') || null,
    conversation: null,
    messages: [],
    conversations: [],
    models: null,
    settings: null,
    home: '',
    workspace: '',
    secrets: [],
    permissions: null,
    tools: [],
    documents: null,
    reminders: [],
    tasks: [],
    executions: [],
    plugins: [],
    pluginDirs: [],
    mcp: [],
    speech: null,
    status: null,
    sending: false,
    micBusy: false,
    recorder: null,
    recordedChunks: [],
    controller: null,
    audio: null,
    speakReplies: localStorage.getItem(STORE.speak) === '1',
    online: true,
    events: null,
  };

  // -------------------------------------------------------------- helpers
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === undefined || value === null || value === false) continue;
        if (key === 'class') node.className = value;
        else if (key === 'text') node.textContent = value;
        else if (key === 'dataset') Object.assign(node.dataset, value);
        else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
        else if (value === true) node.setAttribute(key, '');
        else node.setAttribute(key, String(value));
      }
    }
    for (const child of children.flat()) {
      if (child === undefined || child === null || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function debounce(fn, ms) {
    let timer = null;
    return (...args) => {
      clearTimeout(timer);
      timer = setTimeout(() => fn(...args), ms);
    };
  }

  function relTime(iso) {
    if (!iso) return '';
    const then = new Date(iso).getTime();
    if (Number.isNaN(then)) return '';
    const diff = Math.max(0, (Date.now() - then) / 1000);
    if (diff < 60) return 'just now';
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
    if (diff < 86400 * 7) return `${Math.floor(diff / 86400)}d ago`;
    return new Date(then).toLocaleDateString();
  }

  function formatMs(ms) {
    const n = Number(ms);
    if (!Number.isFinite(n)) return '';
    if (n < 1000) return `${Math.round(n)} ms`;
    return `${(n / 1000).toFixed(1)} s`;
  }

  function setValue(selector, value) {
    const node = $(selector);
    if (node && value !== undefined && value !== null) node.value = value;
  }

  function setChecked(selector, value) {
    const node = $(selector);
    if (node) node.checked = Boolean(value);
  }

  function numValue(selector) {
    const node = $(selector);
    if (!node || node.value === '') return null;
    const n = Number(node.value);
    return Number.isFinite(n) ? n : null;
  }

  let toastTimer = null;
  function toast(message, kind = 'info', ms = 4200) {
    const box = $('#toast');
    if (!box) return;
    box.textContent = message;
    box.className = `toast${kind === 'info' ? '' : ' ' + kind}`;
    box.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.classList.add('hidden'), ms);
  }

  async function api(path, { method = 'GET', body, raw = false, signal, headers = {} } = {}) {
    const opts = { method, headers: { ...headers, 'X-IBI-Token': TOKEN }, signal };
    if (body !== undefined) {
      if (body instanceof Blob || body instanceof ArrayBuffer) {
        opts.body = body;
      } else {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(body);
      }
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (err) {
      if (err && err.name === 'AbortError') throw err;
      throw new Error('Could not reach IBI. Is the server still running?');
    }
    if (!res.ok) {
      let message = `Request failed (${res.status})`;
      const ctype = res.headers.get('Content-Type') || '';
      if (ctype.includes('application/json')) {
        try {
          const data = await res.json();
          if (data && data.error) message = data.error;
        } catch (_) { /* ignore */ }
      }
      const error = new Error(message);
      error.status = res.status;
      throw error;
    }
    if (raw) return res;
    const ctype = res.headers.get('Content-Type') || '';
    if (ctype.includes('application/json')) return res.json();
    return res.text();
  }

  // ---------------------------------------------------------------- theme
  const darkQuery = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function applyTheme() {
    const pref = localStorage.getItem(STORE.theme) || 'system';
    const resolved = pref === 'light' || pref === 'dark' ? pref : darkQuery && darkQuery.matches ? 'dark' : 'light';
    document.documentElement.dataset.theme = resolved;
  }

  function toggleTheme() {
    applyTheme();
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    localStorage.setItem(STORE.theme, next);
    applyTheme();
  }

  // ----------------------------------------------------------------- markdown
  function renderInline(text) {
    const frag = document.createDocumentFragment();
    const pattern = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\*[^*\n]+\*)|(\[[^\]\n]+\]\((https?:\/\/[^\s)]+)\))|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;
    let last = 0;
    let m;
    while ((m = pattern.exec(text)) !== null) {
      if (m.index > last) frag.append(text.slice(last, m.index));
      const tok = m[0];
      if (tok.startsWith('`')) frag.append(el('code', { text: tok.slice(1, -1) }));
      else if (tok.startsWith('**')) frag.append(el('strong', { text: tok.slice(2, -2) }));
      else if (tok.startsWith('*')) frag.append(el('em', { text: tok.slice(1, -1) }));
      else if (tok.startsWith('[')) {
        const lm = /^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/.exec(tok);
        if (lm) frag.append(el('a', { href: lm[2], target: '_blank', rel: 'noopener noreferrer', text: lm[1] }));
        else frag.append(tok);
      } else {
        frag.append(el('a', { href: tok, target: '_blank', rel: 'noopener noreferrer', text: tok }));
      }
      last = m.index + tok.length;
    }
    if (last < text.length) frag.append(text.slice(last));
    return frag;
  }

  function renderMarkdown(text) {
    const container = el('div', { class: 'msg-content' });
    const lines = String(text ?? '').replace(/\r\n/g, '\n').split('\n');
    let i = 0;
    let paragraph = [];
    const flushParagraph = () => {
      if (!paragraph.length) return;
      const p = el('p');
      paragraph.forEach((line, idx) => {
        if (idx) p.append(el('br'));
        p.append(renderInline(line));
      });
      container.append(p);
      paragraph = [];
    };
    while (i < lines.length) {
      const line = lines[i];
      if (/^\s*```/.test(line)) {
        flushParagraph();
        const lang = line.trim().slice(3).trim().replace(/[^a-z0-9_+-]/gi, '');
        const code = [];
        i += 1;
        while (i < lines.length && !/^\s*```/.test(lines[i])) { code.push(lines[i]); i += 1; }
        i += 1;
        const pre = el('pre');
        pre.append(el('code', { text: code.join('\n'), class: lang ? `lang-${lang}` : '' }));
        container.append(pre);
        continue;
      }
      if (!line.trim()) { flushParagraph(); i += 1; continue; }
      const heading = /^(#{1,4})\s+(.*)$/.exec(line);
      if (heading) {
        flushParagraph();
        const h = el(`h${Math.min(6, heading[1].length + 2)}`);
        h.append(renderInline(heading[2]));
        container.append(h);
        i += 1;
        continue;
      }
      if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) { flushParagraph(); container.append(el('hr')); i += 1; continue; }
      if (/^\s*[-*+]\s+/.test(line)) {
        flushParagraph();
        const ul = el('ul');
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          const li = el('li');
          li.append(renderInline(lines[i].replace(/^\s*[-*+]\s+/, '')));
          ul.append(li);
          i += 1;
        }
        container.append(ul);
        continue;
      }
      if (/^\s*\d+[.)]\s+/.test(line)) {
        flushParagraph();
        const ol = el('ol');
        while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
          const li = el('li');
          li.append(renderInline(lines[i].replace(/^\s*\d+[.)]\s+/, '')));
          ol.append(li);
          i += 1;
        }
        container.append(ol);
        continue;
      }
      if (/^\s*>\s?/.test(line)) {
        flushParagraph();
        const bq = el('blockquote');
        const buf = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) { buf.push(lines[i].replace(/^\s*>\s?/, '')); i += 1; }
        const p = el('p');
        buf.forEach((l, idx) => { if (idx) p.append(el('br')); p.append(renderInline(l)); });
        bq.append(p);
        container.append(bq);
        continue;
      }
      paragraph.push(line);
      i += 1;
    }
    flushParagraph();
    return container;
  }

  // -------------------------------------------------------------- status/SSE
  const refreshStatusSoon = debounce(() => refreshStatus(), 300);
  const refreshTasksSoon = debounce(() => refreshTasks(), 200);
  const refreshRemindersSoon = debounce(() => { if (state.view === 'reminders') refreshReminders(); }, 300);
  const refreshPluginsSoon = debounce(() => refreshPlugins(), 300);
  const refreshMcpSoon = debounce(() => refreshMcp(), 300);
  const scheduleConversationReload = debounce(async () => {
    if (state.conversationId && !state.sending) await loadConversation(state.conversationId, { stick: false });
  }, 250);

  function setOnline(ok) {
    if (state.online === ok) return;
    state.online = ok;
    if (!ok) {
      const text = $('#model-pill-text');
      if (text) text.textContent = 'Server unreachable — retrying…';
      const dot = $('#model-dot');
      if (dot) dot.className = 'dot off';
    } else {
      renderStatusPill();
      refreshStatus();
      if (state.conversationId) scheduleConversationReload();
    }
  }

  function connectEvents() {
    if (!window.EventSource) return;
    if (state.events) state.events.close();
    const source = new EventSource(`/api/events?token=${encodeURIComponent(TOKEN)}`);
    state.events = source;
    source.onopen = () => setOnline(true);
    source.onerror = () => setOnline(false);
    const on = (name, fn) => source.addEventListener(name, (ev) => {
      try { fn(JSON.parse(ev.data)); } catch (err) { console.error('IBI event error', name, err); }
    });
    on('message.created', (d) => {
      refreshConversations();
      if (d.conversation_id && d.conversation_id === state.conversationId && !state.sending) scheduleConversationReload();
      if (state.view === 'activity') refreshActivitySoon();
    });
    on('task.updated', (d) => {
      refreshTasksSoon();
      refreshStatusSoon();
      const task = d.task;
      if (task && task.conversation_id === state.conversationId && !state.sending && ['done', 'failed', 'cancelled', 'denied'].includes(task.status)) {
        scheduleConversationReload();
      }
    });
    on('reminder.due', (d) => {
      const reminder = d.reminder || {};
      toast(`Reminder: ${reminder.text || '(no text)'}`, 'ok', 9000);
      refreshRemindersSoon();
      if (state.conversationId && !state.sending) scheduleConversationReload();
    });
    on('reminders.updated', () => refreshRemindersSoon());
    on('settings.updated', (d) => { if (d.settings) state.settings = d.settings; });
    on('model.changed', () => refreshStatusSoon());
    on('plugins.updated', () => { refreshPluginsSoon(); refreshStatusSoon(); });
    on('mcp.updated', () => { refreshMcpSoon(); refreshStatusSoon(); });
  }

  async function refreshStatus() {
    try {
      const st = await api('/api/status');
      state.status = st;
      state.speech = st.speech || null;
      state.mcp = st.mcp || [];
      state.plugins = st.plugins || [];
      state.online = true;
      renderStatusPill();
      updateApprovalBadges();
      updateChatHeader();
      renderSpeechStatus();
      if (state.view === 'settings' && state.plugins.length !== undefined) renderPlugins();
    } catch (_) {
      setOnline(false);
    }
  }

  function renderStatusPill() {
    const st = state.status;
    if (!st) return;
    const model = st.model || {};
    const text = $('#model-pill-text');
    const dot = $('#model-dot');
    const pill = $('#model-pill');
    if (!text || !dot || !pill) return;
    if (model.llm_available) {
      text.textContent = `${model.provider} · ${model.model}`;
      dot.className = 'dot ok';
      pill.title = `Active model: ${model.provider} / ${model.model} — click to manage models`;
    } else {
      text.textContent = `${model.provider} · ${model.model || 'no model'} (not ready)`;
      dot.className = 'dot warn';
      pill.title = `Model not ready: ${model.detail || 'unavailable'} — click to manage models`;
    }
  }

  function pendingApprovalCount() {
    const st = state.status;
    if (st && st.tasks && st.tasks.by_status) return st.tasks.by_status.awaiting_approval || 0;
    return state.tasks.filter((t) => t.status === 'awaiting_approval').length;
  }

  function updateApprovalBadges() {
    const count = pendingApprovalCount();
    const badge = $('#nav-approvals');
    const chip = $('#approval-chip');
    if (badge) {
      badge.textContent = String(count);
      badge.classList.toggle('hidden', count === 0);
    }
    if (chip) {
      chip.textContent = `${count} approval${count === 1 ? '' : 's'} needed`;
      chip.classList.toggle('hidden', count === 0);
    }
  }

  function updateChatHeader() {
    const sub = $('#topbar-sub');
    if (!sub) return;
    if (state.view !== 'chat') { sub.textContent = ''; return; }
    sub.textContent = state.conversation ? state.conversation.title || '' : 'Private by default — runs on your computer';
  }

  // -------------------------------------------------------------- messages
  function renderWelcome() {
    const wrap = el('div', { class: 'welcome' },
      el('img', { src: '/static/assets/logo.svg', width: '56', height: '56', alt: '' }),
      el('h2', { text: 'How can I help?' }),
      el('p', { text: 'Ask in plain language. I can answer with a local model, set reminders, search your documents, automate a browser, run approved commands and more.' }));
    const chips = el('div', { class: 'suggestions' });
    for (const text of SUGGESTIONS) chips.append(el('button', { class: 'suggestion', type: 'button', 'data-suggestion': text, text }));
    wrap.append(chips);
    return wrap;
  }

  function renderTyping() {
    return el('article', { class: 'msg assistant', id: 'typing-indicator' },
      el('div', { class: 'msg-avatar' }, el('img', { src: '/static/assets/logo.svg', alt: '' })),
      el('div', { class: 'msg-body' },
        el('div', { class: 'typing', 'aria-label': 'IBI is thinking' }, el('i'), el('i'), el('i')),
        el('div', { class: 'muted small top-gap', text: 'Thinking… local models on CPU can take a few seconds.' })));
  }

  const STATUS_TAGS = { awaiting_approval: 'warn', queued: 'accent', running: 'accent', done: 'ok', failed: 'danger', denied: 'danger', cancelled: 'danger' };

  function renderApprovalCard(task) {
    const status = task.status || 'awaiting_approval';
    const pending = status === 'awaiting_approval';
    const card = el('div', { class: `approval-card${pending ? '' : ' done'}` });
    card.append(el('div', { class: 'approval-title', text: pending ? 'Approval needed' : `Action ${String(status).replace('_', ' ')}` }));
    card.append(el('div', { class: 'approval-desc', text: `IBI wants to run “${task.description || task.tool}” using the tool ${task.tool}.` }));
    card.append(el('pre', { class: 'approval-args', text: JSON.stringify(task.args || {}, null, 2) }));
    if (pending) {
      const row = el('div', { class: 'approval-actions' });
      row.append(el('button', { class: 'btn primary small', type: 'button', 'data-task-action': 'approve', 'data-task': task.id, text: 'Approve' }));
      row.append(el('button', { class: 'btn danger small', type: 'button', 'data-task-action': 'deny', 'data-task': task.id, text: 'Deny' }));
      row.append(el('span', { class: 'muted small', text: 'Nothing runs until you approve.' }));
      card.append(row);
    } else if (status === 'done' && task.result) {
      card.append(el('pre', { class: 'approval-args', text: String(task.result).slice(0, 2000) }));
    } else if (task.error) {
      card.append(el('div', { class: 'item-sub', text: task.error }));
    }
    return card;
  }

  function renderMessage(msg, index) {
    const meta = msg.meta || {};
    if (msg.role === 'user') {
      return el('article', { class: 'msg user', dataset: { index: String(index) } },
        el('div', { class: 'msg-body', text: msg.content || '' }));
    }
    const isError = meta.kind === 'error' || (meta.kind === 'task_result' && meta.error === true);
    const article = el('article', { class: `msg assistant${isError ? ' error' : ''}`, dataset: { index: String(index) } });
    article.append(el('div', { class: 'msg-avatar' }, el('img', { src: '/static/assets/logo.svg', alt: '' })));
    const body = el('div', { class: 'msg-body' });
    body.append(renderMarkdown(msg.content || ''));

    if (meta.kind === 'approval' && meta.approval && meta.approval.id) {
      const live = state.tasks.find((t) => t.id === meta.approval.id);
      body.append(renderApprovalCard(live ? { ...meta.approval, ...live } : meta.approval));
    }

    if (Array.isArray(meta.sources) && meta.sources.length) {
      const details = el('details', { class: 'sources' });
      details.append(el('summary', { text: `Sources (${meta.sources.length})` }));
      const ol = el('ol');
      for (const src of meta.sources) {
        const li = el('li');
        li.append(el('span', { text: `${src.title || 'Document'}${src.heading ? ' — ' + src.heading : ''} ` }), el('span', { class: 'src-path', text: src.source || '' }));
        ol.append(li);
      }
      details.append(ol);
      body.append(details);
    }

    const tags = [];
    if (meta.used_router && meta.tool) tags.push(el('span', { class: `tag ${meta.ok === false ? 'danger' : 'accent'}`, text: `router · ${meta.tool}` }));
    if (meta.kind === 'llm') {
      if (meta.provider && meta.model) tags.push(el('span', { class: 'tag', text: `${meta.provider} / ${meta.model}` }));
      if (Array.isArray(meta.used_tools) && meta.used_tools.length) tags.push(el('span', { class: 'tag', text: `tools: ${meta.used_tools.join(', ')}` }));
      if (meta.error) tags.push(el('span', { class: 'tag danger', text: 'model error' }));
    }
    if (meta.kind === 'task_result') tags.push(el('span', { class: `tag ${meta.error ? 'danger' : 'ok'}`, text: meta.error ? 'action failed' : 'action completed' }));
    if (meta.kind === 'approval') tags.push(el('span', { class: 'tag warn', text: 'approval request' }));
    if (meta.usage && typeof meta.usage === 'object') {
      const total = meta.usage.total_tokens || ((meta.usage.prompt_tokens || 0) + (meta.usage.completion_tokens || 0));
      if (total) tags.push(el('span', { class: 'tag', text: `${total} tokens` }));
    }
    if (meta.duration_ms !== undefined && meta.duration_ms !== null) tags.push(el('span', { class: 'tag', text: formatMs(meta.duration_ms) }));
    if (tags.length) body.append(el('div', { class: 'msg-meta' }, ...tags));

    const actions = el('div', { class: 'msg-actions' });
    actions.append(el('button', { class: 'link-btn', type: 'button', dataset: { action: 'copy' }, text: 'Copy' }));
    if (msg.content && String(msg.content).length <= 4000) actions.append(el('button', { class: 'link-btn', type: 'button', dataset: { action: 'speak' }, text: 'Speak' }));
    body.append(actions);
    article.append(body);
    return article;
  }

  function renderMessages(stick = true) {
    const inner = $('#messages-inner');
    const box = $('#messages');
    if (!inner || !box) return;
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 140;
    inner.replaceChildren();
    if (!state.messages.length) inner.append(renderWelcome());
    else state.messages.forEach((m, i) => inner.append(renderMessage(m, i)));
    if (state.sending) inner.append(renderTyping());
    if (stick || atBottom) requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
  }

  function renderMessagesSoon() {
    if (state.view === 'chat') requestAnimationFrame(() => renderMessages(false));
  }

  // ------------------------------------------------------------------ chat
  function setSending(on) {
    const btn = $('#send-btn');
    if (!btn) return;
    btn.textContent = on ? 'Stop' : 'Send';
    btn.classList.toggle('stop', on);
    btn.classList.toggle('primary', !on);
  }

  function stopGeneration() {
    if (state.controller) state.controller.abort();
  }

  async function sendMessage(text) {
    text = String(text || '').trim();
    if (!text || state.sending) return;
    state.sending = true;
    setSending(true);
    state.messages = [...state.messages, { role: 'user', content: text, meta: {}, created_at: new Date().toISOString() }];
    renderMessages(true);
    state.controller = new AbortController();
    try {
      const resp = await api('/api/chat', {
        method: 'POST',
        body: { text, conversation_id: state.conversationId, use_router: true, use_rag: true },
        signal: state.controller.signal,
      });
      state.sending = false;
      setSending(false);
      state.conversationId = resp.conversation_id;
      await loadConversation(resp.conversation_id, { stick: true });
      refreshConversations();
      refreshStatusSoon();
      refreshTasksSoon();
      const msg = resp.message || {};
      const kind = msg.meta && msg.meta.kind;
      const failed = msg.meta && msg.meta.error;
      if (state.speakReplies && msg.content && kind !== 'approval' && !failed) speak(msg.content);
    } catch (err) {
      state.sending = false;
      setSending(false);
      if (err && err.name === 'AbortError') {
        toast('Stopped waiting for the reply. If IBI finishes it, it will appear in this conversation.', 'info', 5500);
        renderMessages(true);
      } else {
        state.messages = [...state.messages, { role: 'assistant', content: err.message || 'Something went wrong.', meta: { kind: 'error' } }];
        renderMessages(true);
        toast(err.message || 'Request failed.', 'error');
      }
    } finally {
      state.sending = false;
      setSending(false);
      state.controller = null;
    }
  }

  async function loadConversation(cid, { stick = true } = {}) {
    if (!cid) {
      state.conversationId = null;
      state.conversation = null;
      state.messages = [];
      renderMessages(true);
      updateChatHeader();
      return;
    }
    try {
      const data = await api(`/api/conversations/${encodeURIComponent(cid)}`);
      if (state.conversationId !== cid) return;
      state.conversation = data.conversation;
      state.messages = data.messages || [];
      renderMessages(stick);
      updateChatHeader();
    } catch (err) {
      if (err.status === 404) {
        state.conversationId = null;
        state.conversation = null;
        state.messages = [];
        renderMessages(true);
        updateChatHeader();
        refreshConversations();
      } else {
        toast(err.message, 'error');
      }
    }
  }

  function selectConversation(cid) {
    state.conversationId = cid;
    const url = new URL(location.href);
    if (cid) url.searchParams.set('conversation', cid);
    else url.searchParams.delete('conversation');
    history.replaceState(null, '', url.toString());
    switchView('chat', { skipLoad: true });
    renderConversationList();
    loadConversation(cid, { stick: true });
    const input = $('#composer-input');
    if (input && !WIDGET) input.focus();
  }

  async function newChat() {
    if (state.sending) return;
    state.conversationId = null;
    state.conversation = null;
    state.messages = [];
    const url = new URL(location.href);
    url.searchParams.delete('conversation');
    history.replaceState(null, '', url.toString());
    switchView('chat', { skipLoad: true });
    renderConversationList();
    renderMessages(true);
    updateChatHeader();
    const input = $('#composer-input');
    if (input) input.focus();
  }

  // --------------------------------------------------------- conversations
  async function refreshConversations() {
    try {
      const data = await api('/api/conversations?limit=100');
      state.conversations = data.conversations || [];
      renderConversationList();
    } catch (err) {
      /* offline; the next event or reconnect refreshes the list */
    }
  }

  function renderConversationList() {
    const list = $('#conversation-list');
    if (!list) return;
    list.replaceChildren();
    if (!state.conversations.length) {
      list.append(el('li', { class: 'empty', text: 'No conversations yet.' }));
      return;
    }
    for (const conv of state.conversations) {
      const active = conv.id === state.conversationId;
      const meta = [relTime(conv.updated_at), conv.message_count ? `${conv.message_count} messages` : ''].filter(Boolean).join(' · ');
      const li = el('li', { class: `conv-item${active ? ' active' : ''}` },
        el('button', { class: 'conv-open', type: 'button', title: conv.title || 'New chat', 'data-open': conv.id },
          el('span', { class: 'conv-title', text: conv.title || 'New chat' }),
          el('span', { class: 'conv-meta', text: meta })),
        el('span', { class: 'conv-actions' },
          el('button', { class: 'conv-action', type: 'button', title: 'Rename conversation', 'aria-label': 'Rename conversation', 'data-rename': conv.id, text: '✎' }),
          el('button', { class: 'conv-action', type: 'button', title: 'Delete conversation', 'aria-label': 'Delete conversation', 'data-remove': conv.id, text: '✕' })));
      list.append(li);
    }
  }

  async function renameConversation(cid) {
    const conv = state.conversations.find((c) => c.id === cid);
    const title = window.prompt('Rename conversation', conv ? conv.title : '');
    if (title === null) return;
    if (!title.trim()) { toast('A title is required.', 'error'); return; }
    try {
      const data = await api(`/api/conversations/${encodeURIComponent(cid)}`, { method: 'PATCH', body: { title: title.trim() } });
      if (state.conversation && state.conversation.id === cid) {
        state.conversation = data.conversation;
        updateChatHeader();
      }
      refreshConversations();
    } catch (err) { toast(err.message, 'error'); }
  }

  async function deleteConversation(cid) {
    if (!window.confirm('Delete this conversation and its messages?')) return;
    try {
      await api(`/api/conversations/${encodeURIComponent(cid)}`, { method: 'DELETE' });
      if (state.conversationId === cid) {
        state.conversationId = null;
        state.conversation = null;
        state.messages = [];
        renderMessages(true);
        updateChatHeader();
      }
      refreshConversations();
      refreshStatusSoon();
    } catch (err) { toast(err.message, 'error'); }
  }

  // ------------------------------------------------------------------ views
  function switchView(view, { skipLoad = false } = {}) {
    if (!VIEW_TITLES[view]) view = 'chat';
    state.view = view;
    $$('.nav-item').forEach((btn) => btn.classList.toggle('active', btn.dataset.view === view));
    $$('.view').forEach((sec) => sec.classList.toggle('hidden', sec.id !== `view-${view}`));
    const title = $('#view-title');
    if (title) title.textContent = VIEW_TITLES[view];
    const sidebar = $('.sidebar');
    if (sidebar) sidebar.classList.remove('open');
    updateChatHeader();
    if (skipLoad) return;
    if (view === 'chat') { renderMessages(false); }
    if (view === 'documents') refreshDocuments();
    if (view === 'reminders') refreshReminders();
    if (view === 'activity') refreshActivity();
    if (view === 'settings') refreshSettingsView();
  }

  // -------------------------------------------------------------- documents
  async function refreshDocuments() {
    try {
      const data = await api('/api/documents');
      state.documents = { stats: data.stats || {}, documents: data.documents || [] };
      renderDocuments();
    } catch (err) { toast(err.message, 'error'); }
  }

  function renderDocuments() {
    const data = state.documents;
    if (!data) return;
    const st = data.stats || {};
    const statsEl = $('#docs-stats');
    if (statsEl) statsEl.textContent = `${st.documents || 0} documents · ${st.chunks || 0} chunks · ${st.fts ? 'full-text search' : 'basic search'}${st.embeddings_enabled ? ' + embeddings' : ''}`;
    const rootsEl = $('#docs-roots');
    if (rootsEl) rootsEl.textContent = `Document folders: ${(st.roots || []).join(' · ') || '(none configured)'}`;
    const wrap = $('#docs-list');
    if (!wrap) return;
    wrap.replaceChildren();
    if (!data.documents.length) {
      wrap.append(el('p', { class: 'empty', text: 'Nothing indexed yet. Put files in the document folders (or any folder) and press “Index document folders”.' }));
      return;
    }
    const table = el('table', { class: 'table' });
    table.append(el('thead', null, el('tr', null,
      el('th', { text: 'Title' }), el('th', { text: 'Source' }), el('th', { class: 'num', text: 'Chunks' }), el('th', { text: 'Indexed' }), el('th', { text: '' }))));
    const tbody = el('tbody');
    for (const doc of data.documents) {
      tbody.append(el('tr', null,
        el('td', { class: 'wrap', text: doc.title || doc.source || 'Untitled' }),
        el('td', { class: 'wrap muted small', text: doc.source || '' }),
        el('td', { class: 'num', text: String(doc.chunks ?? '') }),
        el('td', { class: 'muted small', text: relTime(doc.indexed_at) }),
        el('td', null, el('button', { class: 'btn ghost small', type: 'button', 'data-doc-remove': doc.id, text: 'Remove' }))));
    }
    table.append(tbody);
    wrap.append(table);
  }

  function summarizeIndexResult(result) {
    if (!result) return '';
    const parts = [];
    if (result.files_indexed !== undefined) parts.push(`${result.files_indexed} indexed`);
    if (result.skipped !== undefined) parts.push(`${result.skipped} unchanged`);
    if (result.failed !== undefined) parts.push(`${result.failed} failed`);
    if (result.chunks_added !== undefined) parts.push(`${result.chunks_added} chunks`);
    if (result.removed !== undefined) parts.push(`${result.removed} removed`);
    let text = parts.join(' · ') || 'Done.';
    if (Array.isArray(result.errors) && result.errors.length) {
      text += `\nProblems:\n${result.errors.slice(0, 8).join('\n')}`;
    }
    return text;
  }

  async function indexDocuments(path) {
    const notice = $('#docs-index-result');
    try {
      const body = path ? { path } : {};
      const resp = await api('/api/documents/index', { method: 'POST', body });
      state.documents = { stats: resp.stats || {}, documents: resp.documents || [] };
      renderDocuments();
      refreshStatusSoon();
      const onlyErrors = resp.result && resp.result.files_indexed === 0 && resp.result.failed > 0;
      if (notice) {
        notice.textContent = summarizeIndexResult(resp.result);
        notice.className = `notice ${onlyErrors ? 'error' : 'ok'}`;
        notice.classList.remove('hidden');
      }
      toast('Indexing finished.', onlyErrors ? 'error' : 'ok');
    } catch (err) {
      if (notice) { notice.textContent = err.message; notice.className = 'notice error'; notice.classList.remove('hidden'); }
      toast(err.message, 'error');
    }
  }

  async function searchDocuments(query) {
    const box = $('#docs-search-results');
    if (!box) return;
    if (!query.trim()) { box.replaceChildren(); return; }
    try {
      const data = await api('/api/documents/search', { method: 'POST', body: { query: query.trim() } });
      const hits = data.hits || [];
      box.replaceChildren();
      if (!hits.length) { box.append(el('p', { class: 'empty', text: 'No matching passages were found.' })); return; }
      hits.forEach((hit, i) => {
        const meta = [hit.source || '', hit.score !== undefined ? `score ${Number(hit.score).toFixed(2)}` : ''].filter(Boolean).join(' · ');
        box.append(el('div', { class: 'hit' },
          el('div', { class: 'hit-title', text: `[${i + 1}] ${hit.title || 'Untitled'}${hit.heading ? ' — ' + hit.heading : ''}` }),
          el('div', { class: 'hit-meta', text: meta }),
          el('div', { class: 'hit-snippet', text: hit.snippet || hit.content || '' })));
      });
    } catch (err) {
      box.replaceChildren(el('p', { class: 'empty', text: err.message }));
      toast(err.message, 'error');
    }
  }

  // -------------------------------------------------------------- reminders
  async function refreshReminders() {
    try {
      const showDone = $('#reminders-show-done') && $('#reminders-show-done').checked;
      const data = await api(`/api/reminders?limit=200${showDone ? '&include_done=1' : ''}`);
      state.reminders = data.reminders || [];
      renderReminders();
    } catch (err) { toast(err.message, 'error'); }
  }

  function reminderSub(reminder) {
    if (reminder.done) return 'Completed';
    const parts = [];
    if (reminder.due_at) parts.push(`Due ${reminder.due_label || reminder.due_at}`);
    else if (reminder.due_text) parts.push(`Due: ${reminder.due_text}`);
    else parts.push('No due time (stored as a note)');
    if (reminder.notified) parts.push('notified');
    return parts.join(' · ');
  }

  function renderReminders() {
    const box = $('#reminders-list');
    if (!box) return;
    box.replaceChildren();
    if (!state.reminders.length) {
      box.append(el('p', { class: 'empty', text: 'No reminders yet.' }));
      return;
    }
    for (const reminder of state.reminders) {
      const actions = el('div', { class: 'item-actions' });
      if (!reminder.done) actions.append(el('button', { class: 'btn small', type: 'button', 'data-reminder-complete': String(reminder.id), text: 'Complete' }));
      actions.append(el('button', { class: 'btn ghost small', type: 'button', 'data-reminder-delete': String(reminder.id), text: 'Delete' }));
      box.append(el('div', { class: `item${reminder.done ? ' done' : ''}` },
        el('div', { class: 'item-main' },
          el('div', { class: 'item-title', text: reminder.text }),
          el('div', { class: 'item-sub', text: reminderSub(reminder) })),
        actions));
    }
  }

  async function addReminder(text, due) {
    try {
      await api('/api/reminders', { method: 'POST', body: { text, due: due || '' } });
      toast('Reminder saved.', 'ok');
      refreshReminders();
    } catch (err) { toast(err.message, 'error'); }
  }

  // --------------------------------------------------------------- activity
  const refreshActivitySoon = debounce(() => { if (state.view === 'activity') refreshActivity(); }, 400);

  async function refreshTasks() {
    try {
      const data = await api('/api/tasks?limit=50');
      state.tasks = data.tasks || [];
      renderTasks();
      updateApprovalBadges();
      if (state.view === 'chat' && state.messages.some((m) => m.meta && m.meta.kind === 'approval')) renderMessagesSoon();
    } catch (_) { /* offline */ }
  }

  async function refreshActivity() {
    try {
      const [tasksData, execData] = await Promise.all([api('/api/tasks?limit=50'), api('/api/executions?limit=50')]);
      state.tasks = tasksData.tasks || [];
      state.executions = execData.executions || [];
      renderTasks();
      renderExecutions();
      updateApprovalBadges();
      if (state.view === 'chat' && state.messages.some((m) => m.meta && m.meta.kind === 'approval')) renderMessagesSoon();
    } catch (err) { toast(err.message, 'error'); }
  }

  function taskButtons(task) {
    const row = el('div', { class: 'item-actions' });
    if (task.status === 'awaiting_approval') {
      row.append(
        el('button', { class: 'btn primary small', type: 'button', 'data-task-action': 'approve', 'data-task': task.id, text: 'Approve' }),
        el('button', { class: 'btn danger small', type: 'button', 'data-task-action': 'deny', 'data-task': task.id, text: 'Deny' }));
    } else if (task.status === 'queued' || task.status === 'running') {
      row.append(el('button', { class: 'btn danger small', type: 'button', 'data-task-action': 'cancel', 'data-task': task.id, text: 'Cancel' }));
    }
    return row;
  }

  function renderTasks() {
    const box = $('#tasks-list');
    if (!box) return;
    box.replaceChildren();
    if (!state.tasks.length) {
      box.append(el('p', { class: 'empty', text: 'No tasks yet. When IBI needs approval for an action it will appear here.' }));
      return;
    }
    for (const task of state.tasks) {
      const pending = task.status === 'awaiting_approval';
      const main = el('div', { class: 'item-main' });
      const title = el('div', { class: 'item-title' }, `${task.description || task.tool} `, el('span', { class: `tag ${STATUS_TAGS[task.status] || ''}`, text: String(task.status || '').replace('_', ' ') }));
      main.append(title);
      const subParts = [`tool: ${task.tool}`, `created ${relTime(task.created_at)}`];
      if (task.finished_at) subParts.push(`finished ${relTime(task.finished_at)}`);
      if (task.error) subParts.push(task.error);
      main.append(el('div', { class: 'item-sub', text: subParts.join(' · ') }));
      if (task.status === 'done' && task.result) {
        const details = el('details', { class: 'sources' });
        details.append(el('summary', { text: 'Result' }), el('pre', { class: 'approval-args', text: String(task.result).slice(0, 3000) }));
        main.append(details);
      }
      const item = el('div', { class: `item${pending ? ' approval' : ''}` }, main, taskButtons(task));
      box.append(item);
    }
  }

  function renderExecutions() {
    const wrap = $('#executions-list');
    if (!wrap) return;
    wrap.replaceChildren();
    if (!state.executions.length) {
      wrap.append(el('p', { class: 'empty', text: 'No tool runs recorded yet.' }));
      return;
    }
    const table = el('table', { class: 'table' });
    table.append(el('thead', null, el('tr', null,
      el('th', { text: 'Time' }), el('th', { text: 'Tool' }), el('th', { text: 'Status' }), el('th', { class: 'num', text: 'Duration' }), el('th', { text: 'Details' }))));
    const tbody = el('tbody');
    for (const run of state.executions) {
      const detail = [run.args_summary, run.error].filter(Boolean).join(' — ');
      tbody.append(el('tr', null,
        el('td', { class: 'muted small', text: relTime(run.created_at) }),
        el('td', { text: run.tool }),
        el('td', null, el('span', { class: `tag ${run.status === 'ok' || run.status === 'done' ? 'ok' : 'danger'}`, text: run.status })),
        el('td', { class: 'num', text: formatMs(run.duration_ms) }),
        el('td', { class: 'wrap muted small', text: detail || '—' })));
    }
    table.append(tbody);
    wrap.append(table);
  }

  async function taskAction(taskId, action) {
    try {
      const body = action === 'deny' ? { reason: 'Denied by you.' } : {};
      const data = await api(`/api/tasks/${encodeURIComponent(taskId)}/${action}`, { method: 'POST', body });
      const label = action === 'approve' ? 'Approved — running now.' : action === 'deny' ? 'Denied.' : 'Cancelled.';
      toast(label, action === 'approve' ? 'ok' : 'info');
      if (data.task) {
        const idx = state.tasks.findIndex((t) => t.id === taskId);
        if (idx >= 0) state.tasks[idx] = data.task;
        renderTasks();
        if (state.view === 'chat') renderMessages(false);
      }
      refreshTasksSoon();
      refreshStatusSoon();
      if (action !== 'deny' && state.conversationId && !state.sending) scheduleConversationReload();
    } catch (err) {
      toast(err.message, 'error');
      refreshTasks();
      refreshStatusSoon();
    }
  }

  // --------------------------------------------------------------- settings
  async function loadSettings() {
    try {
      const data = await api('/api/settings');
      state.settings = data.settings;
      state.home = data.home || '';
      state.workspace = data.workspace || '';
      state.secrets = data.secrets || [];
      fillSettingsForm();
      renderSecrets();
    } catch (err) { toast(err.message, 'error'); }
  }

  function refreshSettingsView() {
    fillSettingsForm();
    renderPermissions();
    renderPlugins();
    renderMcp();
    renderProviders();
    renderSecrets();
    renderSpeechStatus();
    renderAbout();
    Promise.allSettled([loadSettings(), loadModels(false), refreshPermissions(), refreshPlugins(), refreshMcp()]);
  }

  function fillSettingsForm() {
    const s = state.settings;
    if (!s) return;
    // model parameters
    setValue('#cfg-num-ctx', s.model.num_ctx);
    setValue('#cfg-num-predict', s.model.num_predict);
    setValue('#cfg-temperature', s.model.temperature);
    setValue('#cfg-timeout', s.model.timeout_sec);
    // features
    setChecked('#cfg-local-only', s.privacy.local_only);
    setChecked('#cfg-web-enabled', s.web.enabled);
    setChecked('#cfg-web-localhost', s.web.allow_localhost);
    setChecked('#cfg-terminal-enabled', s.terminal.enabled);
    setChecked('#cfg-browser-enabled', s.browser.enabled);
    setChecked('#cfg-rag-enabled', s.rag.enabled);
    setChecked('#cfg-rag-auto', s.rag.auto_context);
    setChecked('#cfg-rag-embeddings', s.rag.embeddings);
    setChecked('#cfg-speech-enabled', s.speech.enabled);
    // speech
    setValue('#cfg-tts-backend', s.speech.tts_backend);
    setValue('#cfg-tts-voice', s.speech.tts_voice || '');
    setValue('#cfg-tts-rate', s.speech.tts_rate);
    setValue('#cfg-stt-model', s.speech.stt_model);
    setValue('#cfg-stt-language', s.speech.stt_language || '');
    setValue('#cfg-stt-threads', s.speech.stt_cpu_threads);
    // workspace & limits
    setValue('#cfg-workspace', s.files.workspace || state.workspace);
    setValue('#cfg-terminal-timeout', s.terminal.timeout_sec);
    setValue('#cfg-browser-timeout', s.browser.timeout_ms);
    setValue('#cfg-browser-width', s.browser.viewport_width);
    setValue('#cfg-browser-height', s.browser.viewport_height);
    setChecked('#cfg-browser-headless', s.browser.headless);
    setChecked('#cfg-open-browser', s.server.open_browser);
    // api info
    setValue('#api-url', location.origin);
    setValue('#api-token', TOKEN);
    renderAbout();
    renderSpeechStatus();
    renderProviders();
  }

  function renderAbout() {
    const box = $('#about-info');
    if (!box) return;
    const st = state.status || {};
    const rag = st.rag || {};
    box.replaceChildren();
    for (const line of [
      `IBI — Intelligent Personal Assistant, version ${VERSION || st.version || ''}`,
      `Home folder: ${state.home || st.home || ''}`,
      `Workspace: ${(state.settings && state.settings.files && state.settings.files.workspace) || state.workspace || ''}`,
      `Model: ${st.model ? `${st.model.provider} / ${st.model.model} (${st.model.llm_available ? 'ready' : st.model.detail || 'not ready'})` : 'unknown'}`,
      `Tools available: ${st.tools ?? '…'} · Indexed documents: ${rag.documents ?? 0} · Chunks: ${rag.chunks ?? 0}`,
      'MIT License. IBI is an independent project that builds on the MIT-licensed Sara AI Assistant; see NOTICE and UPSTREAM.md in the repository for attribution.',
    ]) {
      box.append(el('div', { text: line }));
    }
  }

  function renderSpeechStatus() {
    const node = $('#speech-status');
    if (!node) return;
    const speech = state.speech;
    if (!speech) { node.textContent = ''; return; }
    const tts = speech.tts || {};
    const stt = speech.stt || {};
    const ttsText = tts.available ? `TTS ready (${tts.backend})` : 'TTS unavailable';
    const sttText = stt.available ? `STT ready (${stt.model})` : 'STT not installed';
    node.textContent = `${ttsText} · ${sttText}${speech.enabled ? '' : ' · voice mode off'}`;
  }

  async function patchSettings(patch, okMessage) {
    try {
      const resp = await api('/api/settings', { method: 'PUT', body: patch });
      state.settings = resp.settings;
      if (resp.mcp) state.mcp = resp.mcp;
      if (resp.plugins) { state.plugins = resp.plugins; renderPlugins(); }
      renderProviders();
      renderAbout();
      refreshStatusSoon();
      if (okMessage) toast(okMessage, 'ok');
      return resp;
    } catch (err) {
      toast(err.message, 'error');
      return null;
    }
  }

  async function saveFeatures() {
    const s = state.settings;
    await patchSettings({
      privacy: { local_only: $('#cfg-local-only').checked },
      web: { enabled: $('#cfg-web-enabled').checked, allow_localhost: $('#cfg-web-localhost').checked },
      terminal: { enabled: $('#cfg-terminal-enabled').checked },
      browser: { enabled: $('#cfg-browser-enabled').checked },
      rag: { enabled: $('#cfg-rag-enabled').checked, auto_context: $('#cfg-rag-auto').checked, embeddings: $('#cfg-rag-embeddings').checked },
      speech: { enabled: $('#cfg-speech-enabled').checked },
    }, 'Features saved.');
    if (s && s.privacy.local_only) refreshStatusSoon();
  }

  async function saveModelParams() {
    const patch = { model: {} };
    const numCtx = numValue('#cfg-num-ctx');
    const numPredict = numValue('#cfg-num-predict');
    const temperature = numValue('#cfg-temperature');
    const timeout = numValue('#cfg-timeout');
    if (numCtx !== null) patch.model.num_ctx = Math.round(numCtx);
    if (numPredict !== null) patch.model.num_predict = Math.round(numPredict);
    if (temperature !== null) patch.model.temperature = temperature;
    if (timeout !== null) patch.model.timeout_sec = Math.round(timeout);
    await patchSettings(patch, 'Generation settings saved.');
  }

  async function saveSpeech() {
    const voice = $('#cfg-tts-voice').value.trim();
    const patch = {
      speech: {
        tts_backend: $('#cfg-tts-backend').value,
        tts_voice: voice,
        stt_model: $('#cfg-stt-model').value,
        stt_language: $('#cfg-stt-language').value.trim() || 'en',
      },
    };
    const rate = numValue('#cfg-tts-rate');
    const threads = numValue('#cfg-stt-threads');
    if (rate !== null) patch.speech.tts_rate = Math.round(rate);
    if (threads !== null) patch.speech.stt_cpu_threads = Math.round(threads);
    await patchSettings(patch, 'Voice settings saved.');
    refreshSpeechStatus();
  }

  async function saveSafety() {
    const patch = {
      files: {},
      terminal: {},
      browser: {},
      server: {},
    };
    const workspace = $('#cfg-workspace').value.trim();
    if (workspace) patch.files.workspace = workspace;
    const termTimeout = numValue('#cfg-terminal-timeout');
    if (termTimeout !== null) patch.terminal.timeout_sec = Math.round(termTimeout);
    const browserTimeout = numValue('#cfg-browser-timeout');
    if (browserTimeout !== null) patch.browser.timeout_ms = Math.round(browserTimeout);
    const vw = numValue('#cfg-browser-width');
    if (vw !== null) patch.browser.viewport_width = Math.round(vw);
    const vh = numValue('#cfg-browser-height');
    if (vh !== null) patch.browser.viewport_height = Math.round(vh);
    patch.browser.headless = $('#cfg-browser-headless').checked;
    patch.server.open_browser = $('#cfg-open-browser').checked;
    const resp = await patchSettings(patch, 'Workspace and limits saved.');
    if (resp) { fillSettingsForm(); refreshStatusSoon(); }
  }

  // ----------------------------------------------------------------- models
  async function loadModels(force) {
    const select = $('#model-select');
    try {
      const data = await api(`/api/models${force ? '?refresh=1' : ''}`);
      state.models = data;
      renderModels();
      renderModelStatus();
      renderProviders();
      return true;
    } catch (err) {
      if (select) { select.replaceChildren(el('option', { value: '', text: 'Providers are not reachable' })); }
      const note = $('#model-status');
      if (note) note.textContent = err.message;
      return false;
    }
  }

  function renderModelStatus() {
    const node = $('#model-status');
    const data = state.models;
    if (!node || !data) return;
    const st = data.status || (state.status && state.status.model) || {};
    const sel = data.selected || { provider: st.provider, model: st.model };
    const entry = (data.models || []).find((m) => m.provider === sel.provider && m.name === sel.model);
    const parts = [`Active: ${sel.provider} / ${sel.model}`, st.llm_available ? 'ready' : st.detail || 'not available'];
    if (entry && entry.note) parts.push(entry.note);
    node.textContent = parts.join(' · ');
  }

  function renderModels() {
    const select = $('#model-select');
    const data = state.models;
    if (!select || !data) return;
    select.replaceChildren();
    const sel = data.selected || {};
    const models = data.models || [];
    const options = [];
    const hasSelected = models.some((m) => m.provider === sel.provider && m.name === sel.model);
    if (!hasSelected && sel.model) {
      options.push(el('option', { value: `${sel.provider}::${sel.model}`, text: `${sel.provider} · ${sel.model} (current, not listed)` }));
    }
    for (const model of models) {
      const bits = [`${model.provider} · ${model.name}`];
      if (model.loaded) bits.push('loaded');
      if (model.label) bits.push(model.label);
      if (model.available === false) bits.push('unavailable');
      const opt = el('option', { value: `${model.provider}::${model.name}`, text: bits.join(' · ') });
      if (model.provider === sel.provider && model.name === sel.model) opt.selected = true;
      options.push(opt);
    }
    if (!options.length) options.push(el('option', { value: '', text: 'No models available — pull one with: ollama pull qwen2.5:1.5b' }));
    select.append(...options);
    if (sel.model && !hasSelected) select.value = `${sel.provider}::${sel.model}`;
  }

  async function applyModel() {
    const select = $('#model-select');
    if (!select || !select.value) { toast('Choose a model first.', 'error'); return; }
    const [provider, ...rest] = select.value.split('::');
    const model = rest.join('::');
    try {
      const resp = await api('/api/models/select', { method: 'POST', body: { provider, model } });
      state.models = resp.models;
      renderModels();
      renderModelStatus();
      renderProviders();
      toast(`Model set to ${provider} / ${model}.`, 'ok');
      refreshStatusSoon();
    } catch (err) { toast(err.message, 'error'); }
  }

  // ------------------------------------------------------------ permissions
  async function refreshPermissions() {
    try {
      const [perm, toolsData] = await Promise.all([api('/api/permissions'), api('/api/tools')]);
      state.permissions = perm;
      state.tools = toolsData.tools || [];
      renderPermissions();
    } catch (err) { toast(err.message, 'error'); }
  }

  function renderPermissions() {
    const perm = state.permissions;
    const wrap = $('#permissions-matrix');
    if (!wrap) return;
    if (!perm) { wrap.replaceChildren(el('p', { class: 'empty', text: 'Loading permissions…' })); return; }
    const policies = (perm.summary && perm.summary.policies) || {};
    const overrides = (perm.summary && perm.summary.overrides) || {};
    const defaults = perm.defaults || {};
    const categories = perm.categories || Object.keys(defaults);
    const note = $('#permissions-note');
    if (note) note.textContent = `${Object.values(overrides).length} tool override(s)`;

    wrap.replaceChildren();
    const table = el('table', { class: 'table' });
    table.append(el('thead', null, el('tr', null, el('th', { text: 'Category' }), el('th', { text: 'What it covers' }), el('th', { text: 'Policy' }))));
    const tbody = el('tbody');
    for (const cat of categories) {
      const current = policies[cat] || defaults[cat] || 'ask';
      const select = el('select', { 'aria-label': `Policy for ${cat}`, 'data-perm-category': cat });
      for (const level of ['allow', 'ask', 'deny']) {
        const opt = el('option', { value: level, text: level === 'allow' ? 'Allow' : level === 'ask' ? 'Ask' : 'Deny' });
        if (level === current) opt.selected = true;
        select.append(opt);
      }
      tbody.append(el('tr', null,
        el('td', null, el('code', { text: cat })),
        el('td', { class: 'muted small', text: CATEGORY_INFO[cat] || '' }),
        el('td', null, select)));
    }
    table.append(tbody);
    wrap.append(table);

    const overrideWrap = $('#tool-overrides-list');
    if (overrideWrap) {
      overrideWrap.replaceChildren();
      const tools = (state.tools || []).filter((t) => t.category !== 'system');
      if (!tools.length) { overrideWrap.append(el('p', { class: 'empty', text: 'No tools to override.' })); return; }
      const otable = el('table', { class: 'table' });
      otable.append(el('thead', null, el('tr', null, el('th', { text: 'Tool' }), el('th', { text: 'Category' }), el('th', { text: 'Override' }))));
      const otbody = el('tbody');
      for (const tool of tools) {
        const current = overrides[tool.name] || '';
        const select = el('select', { 'aria-label': `Override for ${tool.name}`, 'data-perm-tool': tool.name, 'data-category': tool.category });
        const def = el('option', { value: '', text: 'Use category default' });
        if (!current) def.selected = true;
        select.append(def);
        for (const level of ['allow', 'ask', 'deny']) {
          const opt = el('option', { value: level, text: level === 'allow' ? 'Allow' : level === 'ask' ? 'Ask' : 'Deny' });
          if (level === current) opt.selected = true;
          select.append(opt);
        }
        otbody.append(el('tr', null,
          el('td', null, el('code', { text: tool.name })),
          el('td', { class: 'muted small', text: tool.category }),
          el('td', null, select)));
      }
      otable.append(otbody);
      overrideWrap.append(otable);
    }
  }

  async function savePermissions() {
    const policies = {};
    $$('[data-perm-category]').forEach((select) => { policies[select.dataset.permCategory] = select.value; });
    const overrides = {};
    $$('[data-perm-tool]').forEach((select) => { if (select.value) overrides[select.dataset.permTool] = select.value; });
    const resp = await patchSettings({ permissions: { policies, overrides } }, 'Permissions saved.');
    if (resp) refreshPermissions();
  }

  // ------------------------------------------------------ providers & secrets
  function renderProviders() {
    const wrap = $('#providers-list');
    if (!wrap) return;
    const s = state.settings;
    if (!s) { wrap.replaceChildren(); return; }
    const infoByName = {};
    for (const info of ((state.models && state.models.providers) || [])) infoByName[info.name] = info;
    const providers = s.providers || [];
    wrap.replaceChildren();
    const table = el('table', { class: 'table' });
    table.append(el('thead', null, el('tr', null,
      el('th', { text: 'Name' }), el('th', { text: 'Type' }), el('th', { text: 'Endpoint' }), el('th', { text: 'Status' }), el('th', { text: '' }))));
    const tbody = el('tbody');
    for (const provider of providers) {
      const info = infoByName[provider.name] || {};
      const tags = [];
      if (info.available) tags.push(el('span', { class: 'tag ok', text: 'reachable' }));
      else if (info.blocked_by_privacy) tags.push(el('span', { class: 'tag warn', text: 'blocked by local-only' }));
      else tags.push(el('span', { class: 'tag danger', text: 'unreachable' }));
      if (provider.type === 'openai_compatible') {
        tags.push(el('span', { class: `tag ${info.has_api_key ? 'ok' : 'warn'}`, text: info.has_api_key ? 'key set' : 'no key' }));
      }
      const remove = el('button', { class: 'btn ghost small', type: 'button', 'data-provider-remove': provider.name, text: 'Remove', disabled: providers.length <= 1 });
      tbody.append(el('tr', null,
        el('td', null, el('code', { text: provider.name })),
        el('td', { class: 'muted small', text: provider.type === 'ollama' ? 'Ollama (local)' : 'OpenAI-compatible' }),
        el('td', { class: 'wrap muted small', text: provider.base_url }),
        el('td', null, ...tags),
        el('td', null, remove)));
    }
    table.append(tbody);
    wrap.append(table);
  }

  function renderSecrets() {
    const box = $('#secrets-list');
    if (!box) return;
    box.replaceChildren();
    const secrets = state.secrets || [];
    if (!secrets.length) {
      box.append(el('p', { class: 'empty', text: 'No API keys are needed for the built-in Ollama provider.' }));
      return;
    }
    for (const secret of secrets) {
      const input = el('input', {
        type: 'password',
        class: 'secret-input',
        placeholder: secret.configured ? '•••••••• (stored)' : `Paste ${secret.name}`,
        'aria-label': `${secret.name} value`,
        autocomplete: 'off',
        'data-secret-input': secret.name,
      });
      const save = el('button', { class: 'btn small', type: 'button', 'data-secret-save': secret.name, text: 'Save' });
      const remove = el('button', { class: 'btn ghost small', type: 'button', 'data-secret-delete': secret.name, text: 'Remove', disabled: !secret.stored });
      const sub = secret.stored
        ? 'Stored in IBI’s private .env file — the value is never shown again.'
        : secret.configured ? 'Provided by the environment of this process (read-only here).' : 'Not configured yet.';
      box.append(el('div', { class: 'item' },
        el('div', { class: 'item-main' },
          el('div', { class: 'item-title' }, secret.name, ' ', el('span', { class: `tag ${secret.configured ? 'ok' : 'warn'}`, text: secret.configured ? 'configured' : 'not set' })),
          el('div', { class: 'item-sub', text: sub })),
        el('div', { class: 'item-actions' }, input, save, remove)));
    }
  }

  async function saveSecret(name) {
    const input = document.querySelector(`[data-secret-input="${name}"]`);
    if (!input || !input.value.trim()) { toast('Enter a value first.', 'error'); return; }
    try {
      const resp = await api(`/api/secrets/${encodeURIComponent(name)}`, { method: 'PUT', body: { value: input.value.trim() } });
      input.value = '';
      state.secrets = resp.secrets || [];
      renderSecrets();
      toast(`${name} saved.`, 'ok');
      loadModels(false);
      refreshStatusSoon();
    } catch (err) { toast(err.message, 'error'); }
  }

  async function deleteSecret(name) {
    if (!window.confirm(`Remove ${name} from IBI's .env file?`)) return;
    try {
      const resp = await api(`/api/secrets/${encodeURIComponent(name)}`, { method: 'DELETE' });
      state.secrets = resp.secrets || [];
      renderSecrets();
      toast(`${name} removed.`, 'ok');
      loadModels(false);
      refreshStatusSoon();
    } catch (err) { toast(err.message, 'error'); }
  }

  async function addProvider(ev) {
    ev.preventDefault();
    const s = state.settings;
    if (!s) return;
    const name = $('#prov-name').value.trim();
    const type = $('#prov-type').value;
    const url = $('#prov-url').value.trim();
    const keyEnv = $('#prov-keyenv').value.trim();
    if (!name || !url) { toast('Name and base URL are required.', 'error'); return; }
    if ((s.providers || []).some((p) => p.name === name)) { toast(`A provider named '${name}' already exists.`, 'error'); return; }
    if (type === 'openai_compatible' && !keyEnv) { toast('OpenAI-compatible providers need an API key variable name (for example OPENROUTER_API_KEY).', 'error'); return; }
    if (keyEnv && !/^[A-Z][A-Z0-9_]{1,63}$/.test(keyEnv)) { toast('API key variable must be UPPER_SNAKE_CASE.', 'error'); return; }
    const providers = [...(s.providers || []), { name, type, base_url: url, api_key_env: keyEnv, enabled: true, models: [] }];
    const resp = await patchSettings({ providers }, `Provider '${name}' added.`);
    if (resp) {
      $('#provider-form').reset();
      fillSettingsForm();
      loadModels(true);
    }
  }

  async function removeProvider(name) {
    const s = state.settings;
    if (!s) return;
    if (!window.confirm(`Remove provider '${name}'?`)) return;
    const providers = (s.providers || []).filter((p) => p.name !== name);
    if (!providers.length) { toast('At least one provider is required.', 'error'); return; }
    const resp = await patchSettings({ providers }, `Provider '${name}' removed.`);
    if (resp) { fillSettingsForm(); loadModels(true); }
  }

  // -------------------------------------------------------------------- MCP
  async function refreshMcp() {
    try {
      const data = await api('/api/mcp');
      state.mcp = data.servers || [];
      renderMcp();
    } catch (err) { /* offline */ }
  }

  function renderMcp() {
    const wrap = $('#mcp-list');
    if (!wrap) return;
    wrap.replaceChildren();
    const servers = state.mcp || [];
    const configured = (state.settings && state.settings.mcp_servers) || [];
    if (!servers.length && !configured.length) {
      wrap.append(el('p', { class: 'empty', text: 'No MCP servers configured. IBI can also act as an MCP server for other assistants: run “ibi mcp serve”.' }));
      return;
    }
    const table = el('table', { class: 'table' });
    table.append(el('thead', null, el('tr', null,
      el('th', { text: 'Server' }), el('th', { text: 'Command' }), el('th', { text: 'Status' }), el('th', { text: 'Tools' }), el('th', { text: '' }))));
    const tbody = el('tbody');
    for (const server of servers) {
      const tag = server.connected
        ? el('span', { class: 'tag ok', text: 'connected' })
        : el('span', { class: 'tag danger', text: server.enabled ? 'failed' : 'disabled' });
      const detail = server.error ? el('div', { class: 'item-sub', text: server.error }) : null;
      const statusCell = el('td', null, tag, detail);
      const remove = el('button', { class: 'btn ghost small', type: 'button', 'data-mcp-remove': server.name, text: 'Remove' });
      tbody.append(el('tr', null,
        el('td', null, el('code', { text: server.name })),
        el('td', { class: 'wrap muted small', text: [server.command, ...(server.args || [])].join(' ') }),
        statusCell,
        el('td', { class: 'num', text: server.connected ? String((server.tools || []).length) : '—' }),
        el('td', null, remove)));
    }
    table.append(tbody);
    wrap.append(table);
  }

  function parseMcpArgs(raw) {
    const text = raw.trim();
    if (!text) return [];
    if (text.startsWith('[')) {
      const parsed = JSON.parse(text);
      if (!Array.isArray(parsed) || parsed.some((x) => typeof x !== 'string')) throw new Error('Arguments JSON must be an array of strings.');
      return parsed;
    }
    return text.split('\n').map((l) => l.trim()).filter(Boolean);
  }

  function parseEnvLines(raw) {
    const env = {};
    for (const line of raw.split('\n')) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      const idx = trimmed.indexOf('=');
      if (idx <= 0) throw new Error(`Environment line must look like KEY=value: ${trimmed.slice(0, 40)}`);
      env[trimmed.slice(0, idx).trim()] = trimmed.slice(idx + 1).trim();
    }
    return env;
  }

  async function addMcpServer(ev) {
    ev.preventDefault();
    const s = state.settings;
    if (!s) return;
    const name = $('#mcp-name').value.trim();
    const command = $('#mcp-command').value.trim();
    const timeout = numValue('#mcp-timeout');
    let args;
    let env;
    try {
      args = parseMcpArgs($('#mcp-args').value);
      env = parseEnvLines($('#mcp-env').value);
    } catch (err) { toast(err.message, 'error'); return; }
    if (!name || !command) { toast('Name and command are required.', 'error'); return; }
    const existing = s.mcp_servers || [];
    if (existing.some((srv) => srv.name === name)) { toast(`An MCP server named '${name}' already exists.`, 'error'); return; }
    const servers = [...existing, { name, command, args, env, enabled: true, timeout_sec: timeout !== null ? Math.round(timeout) : 30 }];
    const resp = await patchSettings({ mcp_servers: servers }, `MCP server '${name}' added.`);
    if (resp) {
      $('#mcp-form').reset();
      renderMcp();
      refreshStatusSoon();
    }
  }

  async function removeMcpServer(name) {
    const s = state.settings;
    if (!s) return;
    if (!window.confirm(`Remove MCP server '${name}'?`)) return;
    const servers = (s.mcp_servers || []).filter((srv) => srv.name !== name);
    const resp = await patchSettings({ mcp_servers: servers }, `MCP server '${name}' removed.`);
    if (resp) { renderMcp(); refreshStatusSoon(); }
  }

  async function reloadMcp() {
    try {
      const data = await api('/api/mcp/reload', { method: 'POST', body: {} });
      state.mcp = data.servers || [];
      renderMcp();
      toast('MCP servers restarted.', 'ok');
      refreshStatusSoon();
    } catch (err) { toast(err.message, 'error'); }
  }

  // ---------------------------------------------------------------- plugins
  async function refreshPlugins() {
    try {
      const data = await api('/api/plugins');
      state.plugins = data.plugins || [];
      state.pluginDirs = data.dirs || [];
      renderPlugins();
    } catch (err) { /* offline */ }
  }

  function renderPlugins() {
    const box = $('#plugins-list');
    if (!box) return;
    const dirs = $('#plugins-dirs');
    if (dirs) dirs.textContent = state.pluginDirs.length ? `Folders: ${state.pluginDirs.join(' · ')}` : 'Plugin folder: <IBI_HOME>/plugins';
    box.replaceChildren();
    const plugins = state.plugins || [];
    if (!plugins.length) {
      box.append(el('p', { class: 'empty', text: 'No plugins found. Copy examples/plugins/notes into the plugins folder (or add a folder in Settings) and press Load.' }));
      return;
    }
    for (const plugin of plugins) {
      const status = plugin.loaded ? 'loaded' : plugin.error ? 'error' : 'not loaded';
      const tagClass = plugin.loaded ? 'ok' : plugin.error ? 'danger' : '';
      const sub = [
        plugin.description || '',
        plugin.author ? `by ${plugin.author}` : '',
        plugin.tools && plugin.tools.length ? `tools: ${plugin.tools.join(', ')}` : '',
        plugin.error || '',
      ].filter(Boolean).join(' · ');
      const action = plugin.loaded ? 'unload' : 'load';
      box.append(el('div', { class: 'item' },
        el('div', { class: 'item-main' },
          el('div', { class: 'item-title' }, plugin.name, ' ', el('span', { class: `tag ${tagClass}`, text: `${plugin.version || '0.1.0'} · ${status}` })),
          el('div', { class: 'item-sub', text: sub })),
        el('div', { class: 'item-actions' },
          el('button', { class: `btn small${plugin.loaded ? ' ghost' : ''}`, type: 'button', 'data-plugin-action': action, 'data-plugin-name': plugin.name, text: plugin.loaded ? 'Unload' : 'Load' }))));
    }
  }

  async function pluginAction(name, action) {
    try {
      const data = await api(`/api/plugins/${encodeURIComponent(name)}/${action}`, { method: 'POST', body: {} });
      state.plugins = data.plugins || [];
      state.pluginDirs = data.dirs || [];
      renderPlugins();
      toast(`Plugin '${name}' ${action === 'load' ? 'loaded' : 'unloaded'}.`, 'ok');
      refreshStatusSoon();
    } catch (err) {
      toast(err.message, 'error');
      refreshPlugins();
    }
  }

  // ------------------------------------------------------------ voice (UI)
  function syncSpeakButton() {
    const btn = $('#speak-btn');
    if (!btn) return;
    btn.classList.toggle('active', state.speakReplies);
    btn.setAttribute('aria-pressed', String(state.speakReplies));
    btn.title = state.speakReplies ? 'Replies are spoken aloud (click to turn off)' : 'Speak replies aloud';
  }

  async function speak(text) {
    const clean = String(text || '').trim();
    if (!clean) return;
    try {
      const res = await api('/api/speech/tts', { method: 'POST', body: { text: clean }, raw: true });
      const blob = await res.blob();
      if (state.audio) {
        try { state.audio.pause(); } catch (_) { /* ignore */ }
        URL.revokeObjectURL(state.audio.src);
      }
      state.audio = new Audio(URL.createObjectURL(blob));
      await state.audio.play();
    } catch (err) {
      if (err && err.name === 'NotAllowedError') return;
      toast(`Speech failed: ${err.message || err}`, 'error');
    }
  }

  function setMicBusy(on) {
    state.micBusy = on;
    const btn = $('#mic-btn');
    if (btn) btn.classList.toggle('busy', on);
  }

  async function toggleMic() {
    const btn = $('#mic-btn');
    if (state.recorder && state.recorder.state === 'recording') {
      state.recorder.stop();
      return;
    }
    if (state.micBusy) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      toast('Audio recording is not available in this browser.', 'error');
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      toast('Microphone permission was not granted, or no microphone is available.', 'error');
      return;
    }
    const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
    const mime = candidates.find((t) => window.MediaRecorder.isTypeSupported && window.MediaRecorder.isTypeSupported(t)) || '';
    let recorder;
    try {
      recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    } catch (err) {
      stream.getTracks().forEach((t) => t.stop());
      toast('Could not start audio recording in this browser.', 'error');
      return;
    }
    state.recordedChunks = [];
    state.recorder = recorder;
    recorder.ondataavailable = (ev) => { if (ev.data && ev.data.size) state.recordedChunks.push(ev.data); };
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      if (btn) { btn.classList.remove('recording'); btn.title = 'Voice input (offline speech recognition)'; }
      state.recorder = null;
      const type = (recorder.mimeType || 'audio/webm').split(';')[0];
      const blob = new Blob(state.recordedChunks, { type });
      state.recordedChunks = [];
      if (blob.size < 100) { toast('The recording was too short.', 'error'); return; }
      setMicBusy(true);
      const input = $('#composer-input');
      try {
        const result = await api('/api/speech/transcribe', { method: 'POST', body: blob, raw: true, headers: { 'Content-Type': type } });
        const text = String(result.text || '').trim();
        if (text && input) {
          input.value = input.value ? `${input.value.trim()} ${text}` : text;
          autoGrow();
          input.focus();
        } else {
          toast('I could not hear any speech in that recording.', 'info');
        }
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        setMicBusy(false);
      }
    };
    recorder.start();
    if (btn) { btn.classList.add('recording'); btn.title = 'Stop recording'; }
    const status = state.speech;
    if (status && status.stt && status.stt.available === false) {
      toast('Speech recognition is not installed yet — the recording will fail until you install the speech extra.', 'info', 5000);
    }
  }

  const autoGrow = () => {
    const input = $('#composer-input');
    if (!input) return;
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  };

  // ----------------------------------------------------------------- events
  function bindEvents() {
    // nav
    $$('.nav-item').forEach((btn) => btn.addEventListener('click', () => switchView(btn.dataset.view)));
    const themeBtn = $('#theme-toggle');
    if (themeBtn) themeBtn.addEventListener('click', toggleTheme);
    if (darkQuery) {
      const onChange = () => { if ((localStorage.getItem(STORE.theme) || 'system') === 'system') applyTheme(); };
      if (darkQuery.addEventListener) darkQuery.addEventListener('change', onChange);
      else if (darkQuery.addListener) darkQuery.addListener(onChange);
    }
    const newChatBtn = $('#new-chat');
    if (newChatBtn) newChatBtn.addEventListener('click', newChat);
    const pill = $('#model-pill');
    if (pill) pill.addEventListener('click', () => switchView('settings'));
    const approvalChip = $('#approval-chip');
    if (approvalChip) approvalChip.addEventListener('click', () => switchView('activity'));

    // conversation list (delegated)
    const convList = $('#conversation-list');
    if (convList) {
      convList.addEventListener('click', (ev) => {
        const open = ev.target.closest('[data-open]');
        if (open) { selectConversation(open.dataset.open); return; }
        const rename = ev.target.closest('[data-rename]');
        if (rename) { ev.stopPropagation(); renameConversation(rename.dataset.rename); return; }
        const remove = ev.target.closest('[data-remove]');
        if (remove) { ev.stopPropagation(); deleteConversation(remove.dataset.remove); }
      });
    }

    // composer
    const form = $('#composer');
    const input = $('#composer-input');
    if (form && input) {
      form.addEventListener('submit', (ev) => {
        ev.preventDefault();
        if (state.sending) { stopGeneration(); return; }
        const text = input.value.trim();
        if (!text) return;
        input.value = '';
        autoGrow();
        sendMessage(text);
      });
      input.addEventListener('input', autoGrow);
      input.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
          ev.preventDefault();
          if (state.sending) return;
          if (form.requestSubmit) form.requestSubmit();
          else form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
        }
      });
    }
    const micBtn = $('#mic-btn');
    if (micBtn) micBtn.addEventListener('click', toggleMic);
    const speakBtn = $('#speak-btn');
    if (speakBtn) {
      speakBtn.addEventListener('click', () => {
        state.speakReplies = !state.speakReplies;
        if (state.speakReplies) localStorage.setItem(STORE.speak, '1');
        else localStorage.removeItem(STORE.speak);
        syncSpeakButton();
        toast(state.speakReplies ? 'Replies will be spoken aloud.' : 'Spoken replies turned off.', 'info', 2500);
      });
    }

    // message area (delegated)
    const inner = $('#messages-inner');
    if (inner) {
      inner.addEventListener('click', async (ev) => {
        const suggestion = ev.target.closest('[data-suggestion]');
        if (suggestion) { sendMessage(suggestion.dataset.suggestion); return; }
        const taskBtn = ev.target.closest('[data-task-action]');
        if (taskBtn) { await taskAction(taskBtn.dataset.task, taskBtn.dataset.taskAction); return; }
        const actionBtn = ev.target.closest('[data-action]');
        if (!actionBtn) return;
        const article = actionBtn.closest('.msg');
        const msg = article ? state.messages[Number(article.dataset.index)] : null;
        if (!msg) return;
        if (actionBtn.dataset.action === 'copy') {
          try {
            await navigator.clipboard.writeText(String(msg.content || ''));
            toast('Copied to clipboard.', 'ok', 1800);
          } catch (_) { toast('Could not copy to the clipboard.', 'error'); }
        } else if (actionBtn.dataset.action === 'speak') {
          speak(msg.content);
        }
      });
    }

    // documents
    const indexRoots = $('#docs-index-roots');
    if (indexRoots) indexRoots.addEventListener('click', () => indexDocuments(''));
    const indexPathBtn = $('#docs-index-path-btn');
    if (indexPathBtn) indexPathBtn.addEventListener('click', () => {
      const path = ($('#docs-index-path') || {}).value || '';
      if (!path.trim()) { toast('Enter a folder or file path to index.', 'error'); return; }
      indexDocuments(path.trim());
    });
    const searchForm = $('#docs-search-form');
    if (searchForm) searchForm.addEventListener('submit', (ev) => {
      ev.preventDefault();
      searchDocuments(($('#docs-search-input') || {}).value || '');
    });
    const docsClear = $('#docs-clear');
    if (docsClear) docsClear.addEventListener('click', async () => {
      if (!window.confirm('Remove every indexed document from IBI\'s search index? (Your files are not deleted.)')) return;
      try {
        const resp = await api('/api/documents', { method: 'DELETE' });
        state.documents = { stats: resp.stats || {}, documents: [] };
        renderDocuments();
        refreshStatusSoon();
        toast('Search index cleared.', 'ok');
      } catch (err) { toast(err.message, 'error'); }
    });
    const docsList = $('#docs-list');
    if (docsList) docsList.addEventListener('click', async (ev) => {
      const btn = ev.target.closest('[data-doc-remove]');
      if (!btn) return;
      try {
        const resp = await api(`/api/documents/${encodeURIComponent(btn.dataset.docRemove)}`, { method: 'DELETE' });
        state.documents = { stats: resp.stats || {}, documents: resp.documents || [] };
        renderDocuments();
        refreshStatusSoon();
        toast('Document removed from the index.', 'ok');
      } catch (err) { toast(err.message, 'error'); }
    });

    // reminders
    const reminderForm = $('#reminder-form');
    if (reminderForm) reminderForm.addEventListener('submit', (ev) => {
      ev.preventDefault();
      const text = ($('#reminder-text') || {}).value || '';
      const due = ($('#reminder-due') || {}).value || '';
      if (!text.trim()) { toast('Write what you want to be reminded about.', 'error'); return; }
      addReminder(text.trim(), due.trim()).then(() => { reminderForm.reset(); });
    });
    const showDone = $('#reminders-show-done');
    if (showDone) showDone.addEventListener('change', refreshReminders);
    const remindersList = $('#reminders-list');
    if (remindersList) remindersList.addEventListener('click', async (ev) => {
      const complete = ev.target.closest('[data-reminder-complete]');
      const remove = ev.target.closest('[data-reminder-delete]');
      try {
        if (complete) {
          await api(`/api/reminders/${encodeURIComponent(complete.dataset.reminderComplete)}/complete`, { method: 'POST', body: {} });
          refreshReminders();
        } else if (remove) {
          await api(`/api/reminders/${encodeURIComponent(remove.dataset.reminderDelete)}`, { method: 'DELETE' });
          refreshReminders();
        }
      } catch (err) { toast(err.message, 'error'); }
    });

    // activity
    const tasksRefresh = $('#tasks-refresh');
    if (tasksRefresh) tasksRefresh.addEventListener('click', refreshActivity);
    ['#tasks-list'].forEach((selector) => {
      const box = $(selector);
      if (!box) return;
      box.addEventListener('click', (ev) => {
        const btn = ev.target.closest('[data-task-action]');
        if (btn) taskAction(btn.dataset.task, btn.dataset.taskAction);
      });
    });

    // settings buttons
    const bindClick = (selector, handler) => { const node = $(selector); if (node) node.addEventListener('click', handler); };
    bindClick('#model-refresh', async () => {
      const btn = $('#model-refresh');
      if (btn) btn.disabled = true;
      const ok = await loadModels(true);
      if (btn) btn.disabled = false;
      toast(ok ? 'Model list refreshed.' : 'Could not refresh models.', ok ? 'ok' : 'error');
    });
    bindClick('#model-apply', applyModel);
    bindClick('#model-params-save', saveModelParams);
    bindClick('#model-unload', async () => {
      const note = $('#model-unload-note');
      try {
        const resp = await api('/api/models/unload', { method: 'POST', body: {} });
        const text = resp.unloaded && resp.unloaded.length ? `Unloaded: ${resp.unloaded.join(', ')}` : 'Nothing was loaded.';
        if (note) note.textContent = text + (resp.errors && resp.errors.length ? ` (${resp.errors.join('; ')})` : '');
        toast(text, 'ok');
        refreshStatusSoon();
      } catch (err) { toast(err.message, 'error'); }
    });
    bindClick('#features-save', saveFeatures);
    bindClick('#permissions-save', savePermissions);
    bindClick('#speech-save', saveSpeech);
    bindClick('#safety-save', saveSafety);
    bindClick('#mcp-reload', reloadMcp);

    // settings forms
    const providerForm = $('#provider-form');
    if (providerForm) providerForm.addEventListener('submit', addProvider);
    const mcpForm = $('#mcp-form');
    if (mcpForm) mcpForm.addEventListener('submit', addMcpServer);

    // settings delegated clicks
    const settingsView = $('#view-settings');
    if (settingsView) {
      settingsView.addEventListener('click', (ev) => {
        const secretSave = ev.target.closest('[data-secret-save]');
        if (secretSave) { saveSecret(secretSave.dataset.secretSave); return; }
        const secretDelete = ev.target.closest('[data-secret-delete]');
        if (secretDelete) { deleteSecret(secretDelete.dataset.secretDelete); return; }
        const providerRemove = ev.target.closest('[data-provider-remove]');
        if (providerRemove) { removeProvider(providerRemove.dataset.providerRemove); return; }
        const mcpRemove = ev.target.closest('[data-mcp-remove]');
        if (mcpRemove) { removeMcpServer(mcpRemove.dataset.mcpRemove); return; }
        const pluginBtn = ev.target.closest('[data-plugin-action]');
        if (pluginBtn) { pluginAction(pluginBtn.dataset.pluginName, pluginBtn.dataset.pluginAction); return; }
        const copyBtn = ev.target.closest('#api-token-copy');
        if (copyBtn) {
          navigator.clipboard.writeText(TOKEN).then(() => toast('API token copied.', 'ok', 2000)).catch(() => toast('Could not copy the token.', 'error'));
          return;
        }
        const showBtn = ev.target.closest('#api-token-show');
        if (showBtn) {
          const input = $('#api-token');
          if (input) {
            const showing = input.type === 'text';
            input.type = showing ? 'password' : 'text';
            showBtn.textContent = showing ? 'Show' : 'Hide';
          }
        }
      });
    }
  }

  // ------------------------------------------------------------------- init
  async function init() {
    if (WIDGET) document.body.classList.add('widget');
    applyTheme();
    const full = $('#open-full');
    if (full) full.classList.toggle('hidden', !WIDGET);
    setValue('#api-url', location.origin);
    setValue('#api-token', TOKEN);
    syncSpeakButton();
    bindEvents();
    renderMessages(true);
    renderSpeechStatus();
    await Promise.allSettled([refreshStatus(), refreshConversations(), loadSettings(), refreshTasks()]);
    if (state.conversationId) await loadConversation(state.conversationId, { stick: true });
    connectEvents();
    if (WIDGET) {
      const input = $('#composer-input');
      if (input) setTimeout(() => input.focus(), 50);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
