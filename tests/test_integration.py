"""Integration tests against the real world: live Ollama, real Chromium, real Whisper/TTS, real Tk.

These tests are marked ``integration`` and skip themselves when the required
service, model or optional extra is not present on the machine. Run them with::

    pytest -m integration

Unit tests (the default suite) never depend on any of these.
"""

from __future__ import annotations

import os
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from ibi.browser import BrowserError, BrowserSession
from ibi.services import Services

pytestmark = pytest.mark.integration

REAL_OLLAMA = os.environ.get("IBI_TEST_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")


def _ollama_up() -> bool:
    try:
        with urllib.request.urlopen(f"{REAL_OLLAMA}/api/version", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


# --------------------------------------------------------------------------
# live Ollama
# --------------------------------------------------------------------------
def test_live_ollama_router_and_llm_turn(paths, make_config):
    if not _ollama_up():
        pytest.skip(f"no Ollama server reachable at {REAL_OLLAMA}")
    cfg = make_config()
    cfg.providers[0].base_url = REAL_OLLAMA
    cfg.rag.auto_context = False
    cfg.model.num_predict = 48
    services = Services(paths, cfg)
    services.start()
    try:
        listing = services.providers.list_models(force=True)
        info = listing["providers"][0]
        assert info["available"] is True, info
        names = [m["name"] for m in listing["models"]]
        if cfg.model.name not in names:
            pytest.skip(f"model {cfg.model.name} is not pulled (available: {', '.join(names) or 'none'})")
        assert services.providers.status()["llm_available"] is True

        fast = services.agent.handle(None, "what time is it?")
        assert fast.used_router is True and fast.used_tools == ["time_now"]
        assert fast.message["content"].startswith("It's ")

        reply = services.agent.handle(None, "Reply with the single word: pong", use_router=False, use_rag=False)
        text = reply.message["content"].strip()
        assert text, "model returned an empty reply"
        assert "pong" in text.lower(), f"unexpected model reply: {text!r}"
        assert reply.used_router is False and reply.used_tools == []
        assert reply.provider == "ollama" and reply.model == cfg.model.name
        assert reply.duration_ms > 0
        assert reply.conversation_id

        # The same conversation is remembered by the local database.
        saved = services.db.get_conversation(reply.conversation_id)
        assert saved is not None
        roles = [m["role"] for m in services.db.list_messages(reply.conversation_id)]
        assert roles == ["user", "assistant"]
    finally:
        services.stop()


# --------------------------------------------------------------------------
# real Chromium through Playwright
# --------------------------------------------------------------------------
_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>IBI Browser Test</title></head>
<body>
  <h1>Hello from the test page</h1>
  <p>Playwright opened this local page.</p>
  <input id="name" placeholder="Your name">
  <button id="go" onclick="document.getElementById('out').textContent = 'Hi ' + document.getElementById('name').value">Greet</button>
  <p id="out"></p>
  <a href="https://example.com/one">Example One</a>
</body></html>
"""


class _LocalPage:
    def __init__(self) -> None:
        body = _PAGE.encode("utf-8")
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                return

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        outer.url = f"http://127.0.0.1:{self._server.server_address[1]}/"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


def test_live_browser_session_drives_a_local_page(paths, make_config):
    pytest.importorskip("playwright.sync_api")
    page_server = _LocalPage()
    cfg = make_config()
    cfg.server.open_browser = False
    session = BrowserSession(cfg, paths.screenshots_dir)
    try:
        try:
            opened = session.open(page_server.url)
        except BrowserError as exc:
            if "Playwright" in str(exc) or "Chromium" in str(exc):
                pytest.skip(str(exc))
            raise
        assert opened["title"] == "IBI Browser Test" and opened["url"].startswith(page_server.url)

        read = session.read()
        assert "Hello from the test page" in read["text"] and read["truncated"] is False

        session.type_text("#name", "Ada")
        session.click("#go")
        assert "Hi Ada" in session.read()["text"]

        links = session.links()
        assert any(item["text"] == "Example One" and item["href"] == "https://example.com/one" for item in links["links"])

        shot = session.screenshot()
        shot_path = Path(shot["path"])
        assert shot_path.parent == paths.screenshots_dir and shot_path.is_file()
        assert shot_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        session.close()
        page_server.close()
    with pytest.raises(BrowserError):
        session.open(page_server.url)  # a closed session refuses further work


# --------------------------------------------------------------------------
# real offline speech pipeline (SAPI/espeak TTS -> faster-whisper STT)
# --------------------------------------------------------------------------
def test_live_offline_tts_and_whisper_transcription(make_config):
    pytest.importorskip("faster_whisper")
    from ibi.speech.stt import WhisperSTT
    from ibi.speech.tts import detect_backend, synthesize_bytes

    cfg = make_config()
    backend = detect_backend(cfg)
    if not backend:
        pytest.skip("no offline TTS backend available to generate test audio")

    hub = Path.home() / ".cache" / "huggingface" / "hub"
    cached = [m for m in ("tiny.en", "tiny", "base") if (hub / f"models--Systran--faster-whisper-{m}").is_dir()]
    if not cached:
        pytest.skip("no faster-whisper model is cached locally (would need a Hugging Face download)")
    cfg.speech.stt_model = cached[0]
    cfg.speech.stt_language = "en"

    audio = synthesize_bytes("Hello. This is a test of offline speech recognition.", cfg)
    assert audio[:4] == b"RIFF"

    stt = WhisperSTT(cfg)
    result = stt.transcribe_bytes(audio, language="en")
    text = result["text"].lower()
    assert result["model"] == cached[0] and result["duration"] > 0
    assert "hello" in text, f"whisper heard: {text!r}"
    assert "test" in text or "speech" in text, f"whisper heard: {text!r}"
    stt.unload()


# --------------------------------------------------------------------------
# real Tk widget window
# --------------------------------------------------------------------------
def test_live_widget_chat_approval_and_reminder(services):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no display for Tk: {exc}")
    from ibi.widget import IBIWidget

    root.withdraw()
    widget = IBIWidget(root, services)

    def pump_until(predicate, timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                root.update()
            except tk.TclError:
                break
            widget._pump()
            if predicate():
                return
            time.sleep(0.02)
        raise AssertionError("timed out waiting for the widget\n" + widget.text.get("1.0", "end"))

    def send(text: str) -> None:
        widget.entry.insert(0, text)
        widget._on_send()

    def transcript() -> str:
        return widget.text.get("1.0", "end")

    assert "IBI" in transcript()  # welcome message

    # Router fast path, answered off the UI thread.
    send("what time is it?")
    pump_until(lambda: not widget.busy and "It's " in transcript())
    assert widget.cid

    # LLM turn through the fake Ollama server.
    send("tell me a joke")
    pump_until(lambda: not widget.busy and "echo: tell me a joke" in transcript())

    # Approval-gated action: shown inline, then denied.
    send("take a screenshot")
    pump_until(lambda: widget.pending_task is not None and not widget.busy)
    assert widget.pending_task["tool"] == "desktop_screenshot"
    assert "Approval needed" in transcript()
    task_id = widget.pending_task["id"]
    widget._on_deny()
    assert widget.pending_task is None
    assert "Okay, I won't run it." in transcript()
    denied = services.tasks.get(task_id)
    assert denied is not None and denied["status"] == "denied" and denied["error"] == "Denied in the IBI widget."
    assert services.registry.get("desktop_screenshot") is not None  # denied, never executed

    # Reminder due events from the scheduler are surfaced in the window.
    overdue = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat(timespec="seconds")
    services.db.add_reminder("Drink water", overdue)
    assert len(services.scheduler.check_once()) >= 1
    pump_until(lambda: "Drink water" in transcript())

    widget._new_chat()
    assert widget.cid is None and "IBI" in transcript() and "Drink water" not in transcript()
    widget._on_close()
    assert widget.closed is True
