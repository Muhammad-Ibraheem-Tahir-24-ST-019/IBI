"""Shared fixtures: isolated IBI home, fake model servers, wired services and web app."""

from __future__ import annotations

import json as _json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from ibi.config import Config, load_config
from ibi.paths import Paths, get_paths
from ibi.services import Services
from ibi.web.server import WebApp

_UNSET = object()

# Environment variables that could leak from a developer machine into tests.
_SCRUB_ENV = (
    "IBI_HOME",
    "IBI_MODEL",
    "IBI_PROVIDER",
    "IBI_HOST",
    "IBI_PORT",
    "IBI_LOCAL_ONLY",
    "IBI_THEME",
    "IBI_WORKSPACE",
    "IBI_NUM_CTX",
    "IBI_NUM_PREDICT",
    "IBI_TIMEOUT_SEC",
    "IBI_KEEP_ALIVE",
    "IBI_TTS_BACKEND",
    "IBI_STT_MODEL",
    "IBI_PIPER_MODEL",
    "IBI_OPEN_BROWSER",
    "IBI_API_TOKEN",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "OLLAMA_HOST",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _SCRUB_ENV:
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------
# Fake HTTP servers
# ---------------------------------------------------------------------------
class FakeOllama:
    """Minimal in-process imitation of the Ollama HTTP API."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.models = ["qwen2.5:0.5b", "qwen2.5:1.5b", "llama3.2:1b"]
        self.loaded: list[str] = ["qwen2.5:1.5b"]
        self.version = "0.0.0-fake"
        self.chat_replies: list[Any] = []
        self.tags_status: int | None = None
        self.embeddings: list[list[float]] | None = None
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # silence test output
                return

            def _record(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                payload: Any = None
                if raw:
                    try:
                        payload = _json.loads(raw.decode("utf-8"))
                    except Exception:
                        payload = raw.decode("utf-8", "replace")
                record = {
                    "method": method,
                    "path": self.path,
                    "payload": payload,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                }
                with outer._lock:
                    outer.requests.append(record)
                status, body = outer._respond(record)
                data = _json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._record("GET")

            def do_POST(self) -> None:
                self._record("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"

    def _respond(self, record: dict[str, Any]) -> tuple[int, Any]:
        path = record["path"]
        payload = record["payload"] if isinstance(record["payload"], dict) else {}
        if record["method"] == "GET" and path == "/api/version":
            return 200, {"version": self.version}
        if record["method"] == "GET" and path == "/api/tags":
            if self.tags_status is not None:
                return self.tags_status, {"error": "tags unavailable"}
            return 200, {
                "models": [
                    {
                        "name": name,
                        "model": name,
                        "size": 900_000_000,
                        "details": {"parameter_size": "1.5B", "quantization_level": "Q4_K_M", "family": "qwen2"},
                    }
                    for name in self.models
                ]
            }
        if record["method"] == "GET" and path == "/api/ps":
            return 200, {"models": [{"name": name, "model": name} for name in self.loaded]}
        if record["method"] == "POST" and path == "/api/chat":
            reply: Any = None
            if self.chat_replies:
                reply = self.chat_replies.pop(0)
                if callable(reply):
                    reply = reply(record)
            if reply is None:
                messages = payload.get("messages") or []
                last = messages[-1].get("content", "") if messages else ""
                reply = {"model": payload.get("model", "fake"), "message": {"role": "assistant", "content": f"echo: {last}"}}
            if isinstance(reply, tuple):
                return reply
            return 200, reply
        if record["method"] == "POST" and path == "/api/generate":
            return 200, {"model": payload.get("model", ""), "response": "", "done": True}
        if record["method"] == "POST" and path == "/api/embed":
            texts = payload.get("input") or []
            vectors = self.embeddings if self.embeddings is not None else [[1.0, 0.0, 0.0] for _ in texts]
            return 200, {"embeddings": vectors, "model": payload.get("model", "")}
        return 404, {"error": "not found"}

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


class FakeOpenAI:
    """Minimal OpenAI-compatible server (``/v1/models`` and ``/v1/chat/completions``)."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.models = ["gpt-test", "gpt-mini"]
        self.chat_replies: list[Any] = []
        self.required_key = ""
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                return

            def _record(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                payload: Any = None
                if raw:
                    try:
                        payload = _json.loads(raw.decode("utf-8"))
                    except Exception:
                        payload = raw.decode("utf-8", "replace")
                record = {
                    "method": method,
                    "path": self.path,
                    "payload": payload,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                }
                with outer._lock:
                    outer.requests.append(record)
                status, body = outer._respond(record)
                data = _json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._record("GET")

            def do_POST(self) -> None:
                self._record("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def _respond(self, record: dict[str, Any]) -> tuple[int, Any]:
        if self.required_key and record["headers"].get("authorization") != f"Bearer {self.required_key}":
            return 401, {"error": {"message": "invalid api key"}}
        path = record["path"]
        payload = record["payload"] if isinstance(record["payload"], dict) else {}
        if record["method"] == "GET" and path == "/v1/models":
            return 200, {"object": "list", "data": [{"id": m} for m in self.models]}
        if record["method"] == "POST" and path == "/v1/chat/completions":
            reply: Any = None
            if self.chat_replies:
                reply = self.chat_replies.pop(0)
                if callable(reply):
                    reply = reply(record)
            if reply is None:
                messages = payload.get("messages") or []
                last = messages[-1].get("content", "") if messages else ""
                reply = {
                    "model": payload.get("model", "fake"),
                    "choices": [{"message": {"role": "assistant", "content": f"openai-echo: {last}"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
                }
            if isinstance(reply, tuple):
                return reply
            return 200, reply
        return 404, {"error": {"message": "not found"}}

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


@pytest.fixture
def fake_ollama() -> Any:
    server = FakeOllama()
    yield server
    server.close()


@pytest.fixture
def fake_openai() -> Any:
    server = FakeOpenAI()
    yield server
    server.close()


# ---------------------------------------------------------------------------
# IBI fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def home(tmp_path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("IBI_HOME", str(root))
    return root


@pytest.fixture
def paths(home) -> Paths:
    return get_paths(home)


@pytest.fixture
def make_config(paths: Paths):
    def _make(patch: dict[str, Any] | None = None, *, local: bool = True) -> Config:
        cfg = load_config(paths, apply_env=False)
        if patch:
            cfg.apply_patch(patch)
            cfg.normalize(paths)
        return cfg

    return _make


@pytest.fixture
def config(make_config, fake_ollama) -> Config:
    """Default config pointing the ollama provider at the in-process fake server."""
    cfg = make_config()
    cfg.providers[0].base_url = fake_ollama.url
    cfg.server.open_browser = False
    return cfg


@pytest.fixture
def make_services(paths: Paths, config: Config):
    created: list[Services] = []

    def _make(cfg: Config | None = None, *, start: bool = False) -> Services:
        svc = Services(paths, cfg or config)
        created.append(svc)
        if start:
            svc.start()
        return svc

    yield _make
    for svc in reversed(created):
        try:
            svc.stop()
        except Exception:
            pass


@pytest.fixture
def services(make_services, config: Config) -> Services:
    return make_services(config, start=True)


class Response:
    def __init__(self, status: int, headers: dict[str, str], data: Any, raw: bytes):
        self.status = status
        self.headers = headers
        self.data = data
        self.raw = raw

    def __getitem__(self, key: Any) -> Any:
        return self.data[key]


class Client:
    """Tiny HTTP client that never raises on 4xx/5xx so tests can assert on them."""

    def __init__(self, base_url: str, token: str | None = None):
        self.base = base_url.rstrip("/")
        self.token = token

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = _UNSET,
        body: Any = None,
        headers: dict[str, str] | None = None,
        token: Any = _UNSET,
        timeout: float = 30.0,
    ) -> Response:
        hdrs: dict[str, str] = {"Accept": "application/json"}
        if self.token is not None:
            hdrs["X-IBI-Token"] = self.token
        if token is not _UNSET:
            if token is None:
                hdrs.pop("X-IBI-Token", None)
            else:
                hdrs["X-IBI-Token"] = str(token)
        data: bytes | None = None
        if json is not _UNSET:
            data = _json.dumps(json).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        elif body is not None:
            data = body.encode("utf-8") if isinstance(body, str) else body
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                status = resp.status
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
            resp_headers = {k.lower(): v for k, v in exc.headers.items()}
        ctype = resp_headers.get("content-type", "")
        parsed: Any = raw
        if "application/json" in ctype and raw:
            parsed = _json.loads(raw.decode("utf-8"))
        return Response(status, resp_headers, parsed, raw)

    def get(self, path: str, **kw: Any) -> Response:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> Response:
        return self.request("POST", path, **kw)

    def put(self, path: str, **kw: Any) -> Response:
        return self.request("PUT", path, **kw)

    def patch(self, path: str, **kw: Any) -> Response:
        return self.request("PATCH", path, **kw)

    def delete(self, path: str, **kw: Any) -> Response:
        return self.request("DELETE", path, **kw)


@pytest.fixture
def web(services: Services):
    """A live web app bound to an ephemeral loopback port with a fixed API token."""
    token = "test-token-0123456789abcdef"
    app = WebApp(services, host="127.0.0.1", port=0, token=token)
    app.start(background=True)
    try:
        yield app, Client(app.url, token)
    finally:
        app.stop()
