'use strict';

const $ = (sel) => document.querySelector(sel);

const state = {
  conversationId: null,
  busy: false,
  autoSpeak: false,
  recorder: null,
  chunks: [],
  audio: null,
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function scrollToEnd() {
  const box = $('#messages');
  box.scrollTop = box.scrollHeight;
}

function addMessage(role, text) {
  const node = el('div', `msg ${role}`, text);
  $('#messages').appendChild(node);
  scrollToEnd();
  return node;
}

let typingNode = null;

function setTyping(on) {
  if (on && !typingNode) {
    typingNode = el('div', 'msg typing', 'IBI is thinking…');
    $('#messages').appendChild(typingNode);
    scrollToEnd();
  } else if (!on && typingNode) {
    typingNode.remove();
    typingNode = null;
  }
}

function setBusy(busy) {
  state.busy = busy;
  $('#send-btn').disabled = busy;
  $('#page-btn').disabled = busy;
  setTyping(busy);
}

let toastTimer = null;

function toast(text, isError) {
  const box = $('#toast');
  box.textContent = text;
  box.className = `toast${isError ? ' error' : ''}`;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 5000);
}

async function bg(message) {
  try {
    return await chrome.runtime.sendMessage(message);
  } catch (err) {
    return { ok: false, error: String((err && err.message) || err) };
  }
}

async function refreshStatus() {
  const dot = $('#status-dot');
  const label = $('#status-text');
  const r = await bg({ type: 'ibi.status' });
  if (r && r.ok) {
    const data = r.data || {};
    const model = (data.model && data.model.model) || '';
    const ready = Boolean(data.model && data.model.llm_available);
    dot.className = `dot ${ready ? 'ok' : 'warn'}`;
    label.textContent = model ? `${model}${ready ? '' : ' (offline)'}` : 'Connected';
  } else {
    dot.className = 'dot off';
    label.textContent = 'Not connected';
    label.title = (r && r.error) || '';
  }
}

async function speak(text) {
  if (!state.autoSpeak || !text) return;
  const r = await bg({ type: 'ibi.tts', text });
  if (!r || !r.ok) return;
  try {
    if (state.audio) state.audio.pause();
    state.audio = new Audio(`data:audio/wav;base64,${r.data.audioBase64}`);
    await state.audio.play();
  } catch (err) {
    // Autoplay policies can block audio when the popup wasn't interacted with; ignore.
  }
}

function addApproval(task) {
  const card = el('div', 'approval');
  const text = el('div', 'approval-text', `Allow \`${task.description || task.tool}\`?`);
  const allow = el('button', 'allow', 'Allow');
  const deny = el('button', 'deny', 'Deny');
  card.append(text, allow, deny);
  $('#messages').appendChild(card);
  scrollToEnd();

  async function resolve(action) {
    card.classList.add('resolved');
    text.textContent = action === 'approve' ? 'Approved — running…' : 'Denied.';
    const r = await bg({ type: 'ibi.taskAction', taskId: task.id, action });
    if (!r || !r.ok) {
      addMessage('error', (r && r.error) || 'Could not update the task.');
      return;
    }
    if (action !== 'approve') {
      addMessage('assistant', "Okay, I won't run it.");
      return;
    }
    setBusy(true);
    const done = await pollTask(task.id);
    setBusy(false);
    if (!done) {
      addMessage('meta', 'Still running — check Activity in the IBI web UI for the result.');
    } else if (done.status === 'done') {
      addMessage('assistant', done.result || 'Done.');
    } else {
      addMessage('error', `That failed: ${done.error || done.status}`);
    }
  }

  allow.addEventListener('click', () => resolve('approve'));
  deny.addEventListener('click', () => resolve('deny'));
}

async function pollTask(taskId, timeoutMs = 90000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 700));
    const r = await bg({ type: 'ibi.tasks' });
    if (!r || !r.ok) return null;
    const tasks = (r.data && r.data.tasks) || [];
    const task = tasks.find((t) => t.id === taskId);
    if (task && ['done', 'failed', 'denied', 'cancelled'].includes(task.status)) return task;
  }
  return null;
}

async function ask(rawText) {
  const text = String(rawText || '').trim();
  if (!text || state.busy) return;
  addMessage('user', text);
  setBusy(true);
  const payload = { type: 'ibi.ask', text };
  if (state.conversationId) payload.conversationId = state.conversationId;
  const r = await bg(payload);
  setBusy(false);
  if (!r || !r.ok) {
    addMessage('error', (r && r.error) || 'Something went wrong.');
    return;
  }
  const data = r.data || {};
  if (data.conversation_id) state.conversationId = data.conversation_id;
  const reply = (data.message && data.message.content) || 'Done.';
  addMessage('assistant', reply);
  if (data.approval) addApproval(data.approval);
  else speak(reply);
}

async function askAboutPage() {
  if (state.busy) return;
  const page = await bg({ type: 'ibi.page', mode: 'page' });
  if (!page || !page.ok) {
    toast((page && page.error) || 'Could not read this page.', true);
    return;
  }
  const selected = String(page.selection || '').trim();
  if (selected) {
    ask(`Explain this selected text from the page "${page.title}" (${page.url}):\n\n"${selected}"`);
    return;
  }
  const excerpt = String(page.text || '').slice(0, 5000);
  if (!excerpt) {
    toast('No readable text was found on this page.', true);
    return;
  }
  ask(`Summarize this page.\n\nTitle: ${page.title}\nURL: ${page.url}\n\n${excerpt}`);
}

function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || '').split(',')[1] || '');
    reader.onerror = () => reject(reader.error || new Error('Could not read audio.'));
    reader.readAsDataURL(blob);
  });
}

async function toggleMic() {
  const micBtn = $('#mic-btn');
  if (state.recorder && state.recorder.state === 'recording') {
    state.recorder.stop();
    return;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
    toast('Microphone recording is not available in this browser.', true);
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    toast('Microphone permission was denied.', true);
    return;
  }
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
  const mime = candidates.find((m) => MediaRecorder.isTypeSupported(m)) || '';
  try {
    state.recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
  } catch (err) {
    stream.getTracks().forEach((t) => t.stop());
    toast('Could not start recording.', true);
    return;
  }
  state.chunks = [];
  state.recorder.ondataavailable = (event) => {
    if (event.data && event.data.size) state.chunks.push(event.data);
  };
  state.recorder.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop());
    micBtn.classList.remove('recording');
    const blob = new Blob(state.chunks, { type: state.recorder.mimeType || mime || 'audio/webm' });
    if (!blob.size) {
      toast('No audio was recorded.', true);
      return;
    }
    setBusy(true);
    try {
      const audioBase64 = await blobToBase64(blob);
      const r = await bg({ type: 'ibi.transcribe', audioBase64, mime: blob.type || 'audio/webm' });
      if (r && r.ok) {
        $('#input').value = (r.data && r.data.text) || '';
        $('#input').focus();
      } else {
        toast((r && r.error) || 'Transcription failed.', true);
      }
    } catch (err) {
      toast(String((err && err.message) || err), true);
    } finally {
      setBusy(false);
    }
  };
  state.recorder.start();
  micBtn.classList.add('recording');
}

function submitInput() {
  const input = $('#input');
  const value = input.value;
  input.value = '';
  ask(value);
}

async function init() {
  $('#send-btn').addEventListener('click', submitInput);
  $('#input').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      submitInput();
    }
  });
  $('#page-btn').addEventListener('click', askAboutPage);
  $('#mic-btn').addEventListener('click', toggleMic);
  $('#new-chat').addEventListener('click', () => {
    state.conversationId = null;
    $('#messages').textContent = '';
    addMessage('assistant', 'Started a new conversation. Ask me anything, or press Page to summarize the page you are on.\n\nTip: select text on any page, right-click it and choose “Ask IBI”.');
  });
  $('#open-options').addEventListener('click', () => chrome.runtime.openOptionsPage());

  const options = await bg({ type: 'ibi.options' });
  if (options && options.ok) state.autoSpeak = Boolean(options.data.autoSpeak);

  addMessage('assistant', 'Hi! Ask me anything, or press Page to summarize the page you are on.');
  refreshStatus();

  try {
    const pending = await chrome.storage.session.get('pendingAsk');
    if (pending && pending.pendingAsk && pending.pendingAsk.text) {
      const question = pending.pendingAsk.text;
      await chrome.storage.session.remove('pendingAsk');
      ask(question);
    }
  } catch (err) {
    // storage.session is unavailable on very old browsers; ignore.
  }
}

document.addEventListener('DOMContentLoaded', init);
