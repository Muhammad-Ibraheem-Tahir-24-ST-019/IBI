"""Web API and static UI server: auth, CORS/Host guards, every endpoint family, SSE and speech."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from ibi.speech.stt import STTError
from ibi.speech.tts import detect_backend
from ibi.web.server import MAX_JSON_BYTES, WebApp, WebAppError

TOKEN = "test-token-0123456789abcdef"


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def raw_http(app, method: str, path: str, *, headers: dict[str, str] | None = None, body: bytes | None = None, timeout: float = 10):
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=timeout)
    hdrs = {"Host": f"127.0.0.1:{app.port}", "Connection": "close"}
    hdrs.update(headers or {})
    try:
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def read_sse_event(resp, name: str, max_lines: int = 40) -> dict:
    """Read SSE lines from an HTTPResponse until an event called ``name`` is seen."""
    found = False
    for _ in range(max_lines):
        line = resp.readline().decode("utf-8")
        if not line:
            break
        line = line.rstrip("\n")
        if line == f"event: {name}":
            found = True
            continue
        if found and line.startswith("data: "):
            return json.loads(line[len("data: "):])
    raise AssertionError(f"SSE event {name!r} was not received")


# --------------------------------------------------------------------------
# auth, Host and transport guards
# --------------------------------------------------------------------------
def test_health_requires_token(web):
    _app, client = web
    assert client.get("/api/health").status == 200
    missing = client.get("/api/health", token=None)
    assert missing.status == 401 and "token" in missing["error"].lower()
    wrong = client.get("/api/health", token="not-the-token")
    assert wrong.status == 401
    # ?token= is only honoured for the SSE stream.
    assert client.get(f"/api/health?token={TOKEN}", token=None).status == 401
    # The static UI itself is served without an API token (it is just HTML).
    assert client.get("/", token=None).status == 200


def test_invalid_host_header_is_rejected(web):
    app, _ = web
    status, _headers, body = raw_http(app, "GET", "/api/health", headers={"Host": "evil.example", "X-IBI-Token": TOKEN})
    assert status == 403 and b"Invalid Host" in body
    status, _headers, _body = raw_http(app, "GET", "/", headers={"Host": "evil.example"})
    assert status == 403
    status, _headers, _body = raw_http(app, "OPTIONS", "/api/health", headers={"Host": "evil.example", "Origin": f"http://127.0.0.1:{app.port}"})
    assert status == 403
    # Loopback hostnames are fine, including with a port.
    status, _headers, _body = raw_http(app, "GET", "/api/health", headers={"Host": f"localhost:{app.port}", "X-IBI-Token": TOKEN})
    assert status == 200


def test_cors_allows_local_ui_and_extensions_only(web):
    app, client = web
    local_origin = f"http://127.0.0.1:{app.port}"
    ext_origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"

    pre = client.request(
        "OPTIONS",
        "/api/chat",
        headers={
            "Origin": ext_origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, x-ibi-token",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert pre.status == 204
    assert pre.headers["access-control-allow-origin"] == ext_origin
    assert "X-IBI-Token" in pre.headers["access-control-allow-headers"]
    assert pre.headers["access-control-allow-private-network"] == "true"
    assert pre.headers["vary"] == "Origin"

    pre = client.request("OPTIONS", "/api/chat", headers={"Origin": local_origin, "Access-Control-Request-Method": "POST"})
    assert pre.status == 204 and pre.headers["access-control-allow-origin"] == local_origin
    assert "access-control-allow-private-network" not in pre.headers

    evil = client.request("OPTIONS", "/api/chat", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert evil.status == 403 and "Origin" in evil["error"]

    # Simple requests from disallowed origins still work for non-browser clients, but get no CORS grant.
    resp = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert resp.status == 200 and "access-control-allow-origin" not in resp.headers
    resp = client.get("/api/health", headers={"Origin": local_origin})
    assert resp.headers["access-control-allow-origin"] == local_origin
    resp = client.get("/api/health", headers={"Origin": f"http://127.0.0.1:{app.port + 1}"})
    assert "access-control-allow-origin" not in resp.headers
    resp = client.get("/api/health", headers={"Origin": "https://127.0.0.1"})
    assert "access-control-allow-origin" not in resp.headers
    assert app.is_origin_allowed("null") is False
    assert app.is_origin_allowed("chrome-extension://") is False
    assert app.is_origin_allowed("http://localhost:1") is False


def test_routing_distinguishes_405_from_404(web):
    _app, client = web
    assert client.get("/api/nope").status == 404
    assert client.delete("/api/health").status == 405
    assert client.post("/api/settings", json={}).status == 405
    assert client.get("/api/chat").status == 405
    # Auth is checked before routing, so unauthenticated requests never learn which paths exist.
    assert client.get("/api/nope", token=None).status == 401
    assert client.delete("/api/health", token=None).status == 401


def test_request_body_validation(web):
    app, client = web
    text_plain = client.post("/api/chat", body=b'{"text": "hi"}', headers={"Content-Type": "text/plain"})
    assert text_plain.status == 415
    bad_json = client.post("/api/chat", body=b"{not json", headers={"Content-Type": "application/json"})
    assert bad_json.status == 400 and "valid JSON" in bad_json["error"]
    not_object = client.post("/api/chat", json=["hello"])
    assert not_object.status == 400 and "JSON object" in not_object["error"]
    missing_fields = client.post("/api/chat", json={})
    assert missing_fields.status == 400 and "text" in missing_fields["error"]

    headers = {"Content-Type": "application/json", "X-IBI-Token": TOKEN}
    status, _hdrs, body = raw_http(app, "POST", "/api/chat", headers={**headers, "Content-Length": str(MAX_JSON_BYTES + 1)})
    assert status == 413 and b"too large" in body

    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    try:
        conn.putrequest("POST", "/api/chat")
        conn.putheader("Host", f"127.0.0.1:{app.port}")
        conn.putheader("X-IBI-Token", TOKEN)
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        conn.send(b"0\r\n\r\n")
        resp = conn.getresponse()
        assert resp.status == 411
    finally:
        conn.close()


def test_remote_bind_requires_opt_in_and_fixed_token(services):
    cfg = services.config
    cfg.server.host = "0.0.0.0"  # noqa: S104 - simulating a user who configured a public bind address
    cfg.server.allow_remote = False
    cfg.server.token = ""
    cfg.server.port = 0
    with pytest.raises(WebAppError) as exc:
        WebApp(services).bind()
    # allow_remote was false and host came from config: refuse to open a public port.
    assert "Refusing to bind" in str(exc.value)

    # Explicit non-loopback host turns allow_remote on, but still requires a fixed token.
    with pytest.raises(WebAppError) as exc:
        WebApp(services, host="0.0.0.0", port=0).bind()  # noqa: S104 - asserting the refusal path
    assert "fixed API token" in str(exc.value)

    # With a fixed token the app is willing to bind (object only; nothing is started here).
    remote_app = WebApp(services, host="0.0.0.0", port=0, token="fixed-token-123456")  # noqa: S104 - not started
    assert remote_app.allow_remote is True
    assert remote_app.url == "http://127.0.0.1:0/"


def test_keep_alive_survives_request_bodies_the_handler_ignores(web, services):
    """A POST body left unread used to be parsed as the next request line (501) on keep-alive connections."""
    _app, client = web
    conn = http.client.HTTPConnection("127.0.0.1", _app.port, timeout=10)
    headers = {"X-IBI-Token": TOKEN, "Content-Type": "application/json", "Connection": "keep-alive"}

    def exchange(method: str, path: str, body: bytes | None = None) -> tuple[int, bytes]:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()

    try:
        # approve / cancel / complete / unload / reload take no JSON body, yet the UI sends `{}` with them.
        task = services.tasks.create_approval("time_now", {}, description="time_now()")
        status, _ = exchange("POST", f"/api/tasks/{task['id']}/approve", b"{}")
        assert status == 200
        status, body = exchange("GET", "/api/tasks?limit=5")
        assert status == 200 and json.loads(body)["tasks"]

        status, _ = exchange("POST", "/api/reminders/complete-me/complete", b"{}")  # missing id: 404, body still drained
        assert status == 404
        status, body = exchange("GET", "/api/status")
        assert status == 200 and "model" in json.loads(body)

        status, _ = exchange("POST", "/api/models/unload", b"{}")
        assert status == 200
        status, body = exchange("GET", "/api/models")
        assert status == 200 and "models" in json.loads(body)

        status, _ = exchange("POST", "/api/mcp/reload", b"{}")
        assert status == 200

        # An unauthorized POST is rejected before any handler runs; its body must be drained too.
        bad = {"X-IBI-Token": "wrong", "Content-Type": "application/json", "Connection": "keep-alive"}
        conn.request("POST", "/api/models/unload", body=b'{"padding": "xxxxxxxx"}', headers=bad)
        resp = conn.getresponse()
        assert resp.status == 401
        resp.read()
        status, body = exchange("GET", "/api/status")
        assert status == 200 and "model" in json.loads(body)
    finally:
        conn.close()


def test_start_serves_on_a_socket_bound_first(services):
    """`ibi serve` calls bind() (to report a busy port early) and then start(); requests must be answered."""
    unused = WebApp(services, host="127.0.0.1", port=0, token=TOKEN)
    unused.bind()
    unused.stop()  # nothing is serving yet, so stop() must not wait for serve_forever()
    assert not unused.running

    app = WebApp(services, host="127.0.0.1", port=0, token=TOKEN)
    app.bind()
    thread = threading.Thread(target=app.start, kwargs={"background": False}, daemon=True)
    thread.start()
    try:
        status, _, body = raw_http(app, "GET", "/")
        assert status == 200
        assert f'<meta name="ibi-token" content="{TOKEN}">' in body.decode("utf-8")
        app.start()  # already serving: a second start() is a no-op
    finally:
        app.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert not app.running
    loop_app = WebApp(services, host="127.0.0.1", port=0, token="fixed-token-123456")
    assert loop_app.allow_remote is False
    assert loop_app.url == "http://127.0.0.1:0/"


def test_static_ui_security_headers_and_traversal(web):
    app, client = web
    index = client.get("/", token=None)
    assert index.status == 200
    assert index.headers["content-type"].startswith("text/html")
    assert "default-src 'self'" in index.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in index.headers["content-security-policy"]
    assert index.headers["x-frame-options"] == "SAMEORIGIN"
    assert index.headers["x-content-type-options"] == "nosniff"
    assert index.headers["cache-control"] == "no-store"
    html = index.raw.decode("utf-8")
    assert f'<meta name="ibi-token" content="{TOKEN}">' in html
    assert "{{IBI_TOKEN}}" not in html and "{{IBI_VERSION}}" not in html

    js = client.get("/static/app.js", token=None)
    assert js.status == 200 and "javascript" in js.headers["content-type"]
    css = client.get("/static/styles.css", token=None)
    assert css.status == 200 and css.headers["content-type"].startswith("text/css")
    svg = client.get("/static/assets/logo.svg", token=None)
    assert svg.status == 200 and svg.headers["content-type"] == "image/svg+xml"

    for path in (
        "/static/../server.py",
        "/static/..%2fserver.py",
        "/static/../../config.py",
        "/static/missing.js",
        "/static/",
        "/static/assets",
        "/static/__init__.py",
        "/static/%00.js",
    ):
        status, _hdrs, _body = raw_http(app, "GET", path)
        assert status == 404, f"{path} should not be served (got {status})"
    status, _hdrs, _body = raw_http(app, "GET", "/index.html")
    assert status == 200


# --------------------------------------------------------------------------
# status, settings, secrets
# --------------------------------------------------------------------------
def test_status_endpoint_reports_runtime_shape(web, services):
    _app, client = web
    data = client.get("/api/status")
    assert data.status == 200
    body = data.data
    assert body["app"] == "IBI" and body["version"]
    assert body["home"] == str(services.paths.home)
    assert body["model"]["provider"] == "ollama" and body["model"]["model"] == "qwen2.5:1.5b"
    assert body["tools"] >= 25
    assert body["features"]["rag"] is True and body["features"]["terminal"] is True
    assert "speech" in body and "tts" in body["speech"] and "stt" in body["speech"]
    assert isinstance(body["mcp"], list) and isinstance(body["plugins"], list)
    assert isinstance(body["rag"]["documents"], int) and isinstance(body["tasks"]["executions"], int)
    assert isinstance(body["uptime_sec"], int)


def test_settings_get_is_sanitized_and_put_persists_safely(web, services):
    _app, client = web
    got = client.get("/api/settings")
    assert got.status == 200
    body = got.data
    assert body["api_token"] is None
    assert "token" not in body["settings"]["server"]
    assert body["settings"]["server"]["has_token"] is False
    assert TOKEN.encode() not in got.raw
    assert isinstance(body["secrets"], list)
    assert all(set(s) == {"name", "configured", "stored"} for s in body["secrets"])
    assert "terminal" in body["permission_defaults"] and body["permission_defaults"]["terminal"] == "ask"
    assert "desktop" in body["permission_categories"]

    put = client.put("/api/settings", json={"ui": {"theme": "dark"}, "server": {"token": "injected-secret-token", "port": 12345}})
    assert put.status == 200
    updated = put["settings"]
    assert updated["ui"]["theme"] == "dark"
    assert updated["server"]["port"] == 12345
    assert "token" not in updated["server"]
    assert b"injected-secret-token" not in put.raw
    saved = (services.paths.home / "config.json").read_text(encoding="utf-8")
    assert "injected-secret-token" not in saved
    assert '"theme": "dark"' in saved
    assert services.config.server.token == ""

    bad = client.put("/api/settings", json={"model": {"num_ctx": "lots"}})
    assert bad.status == 400 and "num_ctx" in bad["error"]
    assert services.config.model.num_ctx == 4096


def test_secret_api_never_returns_values(web, services):
    _app, client = web
    secret = "sk-live-very-secret-value-123456"
    put = client.put("/api/secrets/OPENAI_API_KEY", json={"value": secret})
    assert put.status == 200
    assert put["name"] == "OPENAI_API_KEY" and put["configured"] is True
    assert secret.encode() not in put.raw
    entry = next(s for s in put["secrets"] if s["name"] == "OPENAI_API_KEY")
    assert entry == {"name": "OPENAI_API_KEY", "configured": True, "stored": True}

    listing = client.get("/api/secrets")
    assert secret.encode() not in listing.raw
    env_text = services.paths.env_file.read_text(encoding="utf-8")
    assert secret in env_text
    if os.name != "nt":
        assert (os.stat(services.paths.env_file).st_mode & 0o777) == 0o600
    assert os.environ.get("OPENAI_API_KEY") == secret

    assert client.put("/api/secrets/OPENAI_API_KEY", json={"value": ""}).status == 400
    assert client.put("/api/secrets/OPENAI_API_KEY", json={"value": 7}).status == 400
    assert client.put("/api/secrets/lowercase_name", json={"value": "x"}).status == 404
    assert client.put("/api/secrets/OPENAI_API_KEY", json={"value": "line1\nEVIL=1"}).status == 400

    removed = client.delete("/api/secrets/OPENAI_API_KEY")
    assert removed.status == 200 and removed["removed"] is True
    # The default config has no cloud providers, so once the key is deleted nothing remains to list.
    assert removed["secrets"] == []
    assert client.get("/api/secrets")["secrets"] == []
    assert secret not in services.paths.env_file.read_text(encoding="utf-8")
    assert "OPENAI_API_KEY" not in os.environ


# --------------------------------------------------------------------------
# models
# --------------------------------------------------------------------------
def test_models_list_select_and_unload(web, services, fake_ollama):
    _app, client = web
    listing = client.get("/api/models?refresh=1")
    assert listing.status == 200
    body = listing.data
    assert body["selected"] == {"provider": "ollama", "model": "qwen2.5:1.5b"}
    assert body["local_only"] is True
    assert "status" in body
    names = [m["name"] for m in body["models"]]
    assert set(names) == {"qwen2.5:0.5b", "qwen2.5:1.5b", "llama3.2:1b"}
    assert [m["model"] for m in body["recommended"]]

    fake_ollama.loaded = ["qwen2.5:1.5b", "llama3.2:1b"]
    selected = client.post("/api/models/select", json={"provider": "ollama", "model": "qwen2.5:0.5b"})
    assert selected.status == 200
    assert selected["selected"] == {"provider": "ollama", "model": "qwen2.5:0.5b"}
    unloaded = sorted(r["payload"]["model"] for r in fake_ollama.requests if r["path"] == "/api/generate")
    assert unloaded == ["llama3.2:1b", "qwen2.5:1.5b"]
    assert services.config.model.name == "qwen2.5:0.5b"
    assert '"name": "qwen2.5:0.5b"' in (services.paths.home / "config.json").read_text(encoding="utf-8")

    assert client.post("/api/models/select", json={"provider": "ollama", "model": "ghost:9b"}).status == 400
    assert client.post("/api/models/select", json={"provider": "ollama"}).status == 400
    assert client.post("/api/models/select", json={"provider": 1, "model": "x"}).status == 400

    fake_ollama.loaded = ["qwen2.5:0.5b"]
    unload = client.post("/api/models/unload")
    assert unload.status == 200
    assert unload["unloaded"] == ["qwen2.5:0.5b"] and unload["errors"] == []


# --------------------------------------------------------------------------
# conversations and chat
# --------------------------------------------------------------------------
def test_conversation_crud(web):
    _app, client = web
    created = client.post("/api/conversations", json={"title": "  Project notes  "})
    assert created.status == 201
    conv = created["conversation"]
    assert conv["title"] == "Project notes"
    cid = conv["id"]

    default = client.post("/api/conversations")
    assert default.status == 201 and default["conversation"]["title"] == "New chat"
    assert client.post("/api/conversations", json={"title": 12}).status == 400

    listed = client.get("/api/conversations?limit=10")
    assert listed.status == 200
    assert {c["id"] for c in listed["conversations"]} == {cid, default["conversation"]["id"]}

    detail = client.get(f"/api/conversations/{cid}")
    assert detail.status == 200 and detail["messages"] == []

    renamed = client.patch(f"/api/conversations/{cid}", json={"title": "Renamed"})
    assert renamed.status == 200 and renamed["conversation"]["title"] == "Renamed"
    assert client.patch(f"/api/conversations/{cid}", json={"title": "  "}).status == 400
    assert client.patch("/api/conversations/c_missing", json={"title": "x"}).status == 404

    assert client.delete(f"/api/conversations/{cid}").status == 200
    assert client.get(f"/api/conversations/{cid}").status == 404
    assert client.delete(f"/api/conversations/{cid}").status == 404
    assert client.get("/api/conversations/../settings").status in (401, 404)


def test_chat_router_llm_and_approval_flow(web, services, fake_ollama):
    _app, client = web

    # 1. Router fast path: no LLM call, instant answer.
    first = client.post("/api/chat", json={"text": "what time is it?"})
    assert first.status == 200
    body = first.data
    assert body["used_router"] is True and body["provider"] == "router" and body["model"] == ""
    assert body["used_tools"] == ["time_now"]
    assert body["approval"] is None
    cid = body["conversation_id"]
    assert ":" in body["message"]["content"]
    assert [r for r in fake_ollama.requests if r["path"] == "/api/chat"] == []
    detail = client.get(f"/api/conversations/{cid}")
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    assert detail["conversation"]["title"] == "what time is it?"

    # 2. Router path that needs approval: returns the pending task, nothing runs yet.
    shot = client.post("/api/chat", json={"text": "take a screenshot", "conversation_id": cid})
    assert shot.status == 200
    approval = shot["approval"]
    assert approval["status"] == "awaiting_approval" and approval["tool"] == "desktop_screenshot"
    assert shot["message"]["meta"]["kind"] == "approval"
    assert shot["used_router"] is True and shot["provider"] == "router"
    task_id = approval["id"]
    tasks = client.get("/api/tasks?status=awaiting_approval")
    assert any(t["id"] == task_id for t in tasks["tasks"])

    denied = client.post(f"/api/tasks/{task_id}/deny", json={"reason": "Not needed"})
    assert denied.status == 200
    assert denied["task"]["status"] == "denied" and denied["task"]["error"] == "Not needed"
    assert client.post(f"/api/tasks/{task_id}/deny", json={"reason": "again"}).status == 409
    last = client.get(f"/api/conversations/{cid}")["messages"][-1]
    assert last["meta"]["kind"] == "approval_denied" and "was not approved" in last["content"]

    # 3. Approving a queued task executes it in the background worker and records the result.
    task = services.tasks.create_approval("time_now", {}, conversation_id=cid, description="time_now()")
    approved = client.post(f"/api/tasks/{task['id']}/approve")
    assert approved.status == 200 and approved["task"]["status"] == "queued"
    done = services.tasks.wait(task["id"], timeout=10)
    assert done["status"] == "done" and done["result"].startswith("It's ")
    done_list = client.get("/api/tasks?status=done&limit=20")
    assert any(t["id"] == task["id"] for t in done_list["tasks"])
    history = client.get("/api/executions?limit=5")
    assert history.status == 200
    assert history["executions"][0]["tool"] == "time_now" and history["executions"][0]["status"] == "ok"
    assert client.post(f"/api/tasks/{task['id']}/approve").status == 409
    assert client.post("/api/tasks/t_missing/approve").status == 404

    # 4. Cancelling a pending task.
    pending = services.tasks.create_approval("desktop_screenshot", {}, conversation_id=cid, description="shot")
    cancelled = client.post(f"/api/tasks/{pending['id']}/cancel")
    assert cancelled.status == 200 and cancelled["task"]["status"] == "cancelled"
    # Cancelling again is idempotent and leaves the task cancelled.
    again = client.post(f"/api/tasks/{pending['id']}/cancel")
    assert again.status == 200 and again["task"]["status"] == "cancelled"
    assert client.post(f"/api/tasks/{pending['id']}/approve").status == 409

    # 5. LLM path with the (fake) Ollama server.
    fake_ollama.chat_replies.append(
        {"model": "qwen2.5:1.5b", "message": {"role": "assistant", "content": "Hello from the model."}, "eval_count": 5}
    )
    reply = client.post("/api/chat", json={"text": "Say something nice to me please"})
    assert reply.status == 200
    assert reply["used_router"] is False and reply["provider"] == "ollama" and reply["model"] == "qwen2.5:1.5b"
    assert reply["message"]["content"] == "Hello from the model."
    assert reply["message"]["meta"]["kind"] == "llm" and reply["message"]["meta"]["error"] is False

    # 6. Input validation.
    assert client.post("/api/chat", json={"text": "   "}).status == 400
    assert client.post("/api/chat", json={"text": "hi", "use_router": "yes"}).status == 400
    assert client.post("/api/chat", json={"text": "hi", "use_rag": 1}).status == 400
    assert client.post("/api/chat", json={"text": "hi", "conversation_id": 5}).status == 400


# --------------------------------------------------------------------------
# reminders
# --------------------------------------------------------------------------
def test_reminder_endpoints(web):
    _app, client = web
    created = client.post("/api/reminders", json={"text": "Stretch your legs", "due": "in 10 minutes"})
    assert created.status == 201
    reminder = created["reminder"]
    assert reminder["text"] == "Stretch your legs" and reminder["due_at"] is not None
    assert reminder["due_text"] == "in 10 minutes" and reminder["due_label"]
    standalone = client.post("/api/reminders", json={"text": "Buy milk"})
    assert standalone.status == 201 and standalone["reminder"]["due_at"] is None

    assert client.post("/api/reminders", json={"text": ""}).status == 400
    assert client.post("/api/reminders", json={"text": "x", "due": 5}).status == 400
    bad_due = client.post("/api/reminders", json={"text": "x", "due": "whenever the mood strikes"})
    assert bad_due.status == 400 and "Could not understand" in bad_due["error"]

    listed = client.get("/api/reminders")
    assert listed.status == 200
    ids = {r["id"] for r in listed["reminders"]}
    assert ids == {reminder["id"], standalone["reminder"]["id"]}

    assert client.post(f"/api/reminders/{reminder['id']}/complete").status == 200
    remaining = client.get("/api/reminders")["reminders"]
    assert [r["id"] for r in remaining] == [standalone["reminder"]["id"]]
    everything = client.get("/api/reminders?include_done=1")["reminders"]
    done = next(r for r in everything if r["id"] == reminder["id"])
    assert done["done"] == 1
    assert client.post("/api/reminders/999999/complete").status == 404
    assert client.post("/api/reminders/notanumber/complete").status == 404

    assert client.delete(f"/api/reminders/{standalone['reminder']['id']}").status == 200
    assert client.delete(f"/api/reminders/{standalone['reminder']['id']}").status == 404
    assert client.delete("/api/reminders/abc").status == 404
    assert client.get("/api/reminders")["reminders"] == []


# --------------------------------------------------------------------------
# documents (RAG)
# --------------------------------------------------------------------------
def test_document_endpoints(web, services, tmp_path):
    _app, client = web
    docs_dir = services.paths.docs_dir
    (docs_dir / "handbook.md").write_text(
        "# Apollo Handbook\n\n## Vacation\n\nEmployees receive 25 vacation days per year.\n", encoding="utf-8"
    )
    empty = client.get("/api/documents")
    assert empty.status == 200 and empty["stats"]["documents"] == 0 and empty["documents"] == []

    indexed = client.post("/api/documents/index")
    assert indexed.status == 200
    assert indexed["result"]["files_indexed"] == 1 and indexed["stats"]["documents"] == 1
    docs = indexed["documents"]
    assert len(docs) == 1 and docs[0]["title"] == "handbook"

    found = client.post("/api/documents/search", json={"query": "vacation days", "top_k": 3})
    assert found.status == 200
    assert found["hits"][0]["title"] == "handbook" and "25 vacation days" in found["hits"][0]["content"]
    assert client.post("/api/documents/search", json={"query": "  "}).status == 400
    assert client.post("/api/documents/search", json={"query": "vacation", "top_k": 0}).status == 400
    assert client.post("/api/documents/search", json={"query": "vacation", "top_k": 21}).status == 400
    assert client.post("/api/documents/search", json={"query": "vacation", "top_k": "2"}).status == 400
    assert client.post("/api/documents/search", json={"query": "vacation", "top_k": True}).status == 400

    assert client.post("/api/documents/index", json={"path": 7}).status == 400
    missing = client.post("/api/documents/index", json={"path": str(tmp_path / "nope.md")})
    assert missing.status == 400 and "does not exist" in missing["error"]

    outside = tmp_path / "outside.md"
    outside.write_text("# Outside\n\nA file the user explicitly asked to index.\n", encoding="utf-8")
    extra = client.post("/api/documents/index", json={"path": str(outside)})
    assert extra.status == 200 and extra["result"]["files_indexed"] == 1
    assert {d["title"] for d in extra["documents"]} == {"handbook", "outside"}

    doc_id = next(d["id"] for d in docs if d["title"] == "handbook")
    removed = client.delete(f"/api/documents/{doc_id}")
    assert removed.status == 200 and removed["removed"] is True
    assert {d["title"] for d in removed["documents"]} == {"outside"}
    assert client.delete(f"/api/documents/{doc_id}").status == 404
    assert client.post("/api/documents/search", json={"query": "vacation days"})["hits"] == []

    cleared = client.delete("/api/documents")
    assert cleared.status == 200 and cleared["removed"] == 1 and cleared["stats"]["documents"] == 0
    assert client.get("/api/documents")["documents"] == []


# --------------------------------------------------------------------------
# tools, permissions, plugins, MCP
# --------------------------------------------------------------------------
def test_tools_and_permissions_endpoints(web):
    _app, client = web
    tools = client.get("/api/tools")
    assert tools.status == 200
    by_name = {t["name"]: t for t in tools["tools"]}
    assert {"time_now", "terminal_run", "desktop_screenshot", "web_fetch", "files_write", "docs_search"} <= set(by_name)
    assert by_name["time_now"]["policy"] == "allow" and by_name["time_now"]["category"] == "system"
    assert by_name["terminal_run"]["category"] == "terminal" and by_name["terminal_run"]["policy"] == "ask"
    assert by_name["desktop_screenshot"]["category"] == "desktop" and by_name["desktop_screenshot"]["policy"] == "ask"
    assert by_name["web_fetch"]["policy"] == "allow"  # reading public web pages is allowed without a prompt
    assert by_name["files_write"]["policy"] == "ask"
    assert all("parameters" in t and "description" in t and "risk" in t for t in tools["tools"])

    perms = client.get("/api/permissions")
    assert perms.status == 200
    body = perms.data
    assert body["defaults"]["terminal"] == "ask" and body["defaults"]["system"] == "allow"
    assert {"system", "web", "docs", "reminders", "files_read", "files_write", "desktop", "terminal", "browser", "mcp", "plugins"} <= set(body["categories"])
    assert body["summary"]["policies"]["terminal"] == "ask" and body["summary"]["policies"]["system"] == "allow"
    assert body["summary"]["overrides"] == {}
    assert any(t["name"] == "terminal_run" and t["category"] == "terminal" for t in body["tools"])


def test_plugin_endpoints_load_and_unload(web, services):
    _app, client = web
    source = Path(__file__).resolve().parents[1] / "examples" / "plugins" / "notes"
    shutil.copytree(source, services.paths.plugins_dir / "notes")
    services.plugins.reload()

    listed = client.get("/api/plugins")
    assert listed.status == 200
    assert str(services.paths.plugins_dir) in listed["dirs"]
    notes = next(p for p in listed["plugins"] if p["name"] == "notes")
    assert notes["loaded"] is False and notes["enabled"] is False and notes["tools"] == []
    assert notes["description"] and notes["version"] == "1.0.0"

    loaded = client.post("/api/plugins/notes/load")
    assert loaded.status == 200
    notes = next(p for p in loaded["plugins"] if p["name"] == "notes")
    assert notes["loaded"] is True and notes["enabled"] is True
    assert set(notes["tools"]) == {"notes_add", "notes_list", "notes_search"}
    assert services.registry.get("notes_add") is not None
    assert "notes" in services.config.plugins.enabled
    assert "notes" in (services.paths.home / "config.json").read_text(encoding="utf-8")
    tool = next(t for t in client.get("/api/tools")["tools"] if t["name"] == "notes_add")
    assert tool["category"] == "plugins" and tool["policy"] == "ask"

    bad = client.post("/api/plugins/ghost/load")
    assert bad.status == 400 and "not found" in bad["error"]

    unloaded = client.post("/api/plugins/notes/unload")
    assert unloaded.status == 200
    notes = next(p for p in unloaded["plugins"] if p["name"] == "notes")
    assert notes["loaded"] is False and notes["enabled"] is False
    assert services.registry.get("notes_add") is None
    assert "notes" not in services.config.plugins.enabled


def test_mcp_endpoints_without_servers(web):
    _app, client = web
    status = client.get("/api/mcp")
    assert status.status == 200 and status["servers"] == []
    reloaded = client.post("/api/mcp/reload")
    assert reloaded.status == 200 and reloaded["servers"] == []


# --------------------------------------------------------------------------
# speech
# --------------------------------------------------------------------------
def test_speech_status_endpoint(web):
    _app, client = web
    status = client.get("/api/speech/status")
    assert status.status == 200
    body = status.data
    assert isinstance(body["enabled"], bool)
    assert set(body["tts"]) == {"backend", "configured", "available", "voice"}
    assert set(body["stt"]) == {"configured", "model", "available", "detail", "language"}
    assert isinstance(body["tts"]["available"], bool) and isinstance(body["stt"]["available"], bool)


def test_speech_tts_endpoint(web, services):
    _app, client = web
    assert client.post("/api/speech/tts", json={"text": ""}).status == 400
    assert client.post("/api/speech/tts", json={"text": 5}).status == 400
    backend = detect_backend(services.config)
    if backend is None:
        pytest.skip("no offline TTS backend installed on this machine")
    resp = client.post("/api/speech/tts", json={"text": "Hello from IBI."})
    assert resp.status == 200
    assert resp.headers["content-type"] == "audio/wav"
    assert resp.raw[:4] == b"RIFF" and resp.raw[8:12] == b"WAVE" and len(resp.raw) > 1000


def test_speech_transcribe_endpoint(web, services, monkeypatch):
    _app, client = web
    wrong_type = client.post("/api/speech/transcribe", body=b"x" * 200, headers={"Content-Type": "text/plain"})
    assert wrong_type.status == 415
    too_short = client.post("/api/speech/transcribe", body=b"RIFF" * 5, headers={"Content-Type": "audio/wav"})
    assert too_short.status == 400 and "empty" in too_short["error"]

    calls = []

    def fake_transcribe(body, suffix=".webm", language=None):
        calls.append({"size": len(body), "suffix": suffix, "language": language})
        return {"text": "hello ibi", "language": "en", "duration": 1.5}

    monkeypatch.setattr(services.stt, "transcribe_bytes", fake_transcribe)
    ok = client.post("/api/speech/transcribe", body=b"OggS" + b"\x00" * 300, headers={"Content-Type": "audio/webm;codecs=opus"})
    assert ok.status == 200 and ok["text"] == "hello ibi"
    assert calls == [{"size": 304, "suffix": ".webm", "language": services.config.speech.stt_language or None}]

    def broken_transcribe(body, suffix=".webm", language=None):
        raise STTError("Speech recognition is not installed. Install with: pip install 'ibi[speech]'")

    monkeypatch.setattr(services.stt, "transcribe_bytes", broken_transcribe)
    failed = client.post("/api/speech/transcribe", body=b"RIFF" + b"\x00" * 300, headers={"Content-Type": "audio/wav"})
    assert failed.status == 503 and "Speech recognition" in failed["error"]


# --------------------------------------------------------------------------
# SSE stream
# --------------------------------------------------------------------------
def test_sse_stream_requires_token_and_delivers_events(web, services):
    app, _client = web
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    try:
        conn.request("GET", "/api/events", headers={"Host": f"127.0.0.1:{app.port}"})
        resp = conn.getresponse()
        assert resp.status == 401
        resp.read()
    finally:
        conn.close()

    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=15)
    try:
        conn.request("GET", f"/api/events?token={TOKEN}", headers={"Host": f"127.0.0.1:{app.port}"})
        resp = conn.getresponse()
        assert resp.status == 200
        assert resp.getheader("Content-Type").startswith("text/event-stream")
        assert resp.getheader("Cache-Control") == "no-store"
        assert resp.readline().strip() == b"retry: 3000"
        assert resp.readline().strip() == b""

        services.bus.publish("test.ping", {"value": 42})
        assert read_sse_event(resp, "test.ping") == {"value": 42}

        # A due reminder triggers the scheduler, which publishes reminder.due on the bus.
        services.db.add_reminder("Drink water", time.time() - 5)
        threading.Thread(target=services.scheduler.check_once, daemon=True).start()
        due = read_sse_event(resp, "reminder.due")
        assert due["reminder"]["text"] == "Drink water"
    finally:
        conn.close()
