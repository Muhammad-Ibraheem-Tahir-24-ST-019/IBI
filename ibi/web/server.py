"""Local HTTP API and static web UI for IBI.

Security model (defence in depth; loopback-only by default):

* Binds to ``127.0.0.1`` unless ``server.allow_remote`` is enabled together with
  a fixed API token.
* Every ``/api/*`` request must present the API token (``X-IBI-Token`` header,
  or ``?token=`` for the SSE stream, which cannot set headers).
* The ``Host`` header must be a loopback name (DNS-rebinding protection).
* Cross-origin requests are answered only for the local UI origin and
  ``chrome-extension://`` origins, never for arbitrary websites.
* JSON bodies must be ``application/json`` and are size limited.
* Static files are confined to the packaged ``static/`` directory.
"""

from __future__ import annotations

import hmac
import html
import json
import os
import queue
import re
import secrets as _secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .. import APP_NAME, __version__
from ..config import DEFAULT_PERMISSION_POLICIES, DEFAULT_TOOL_CATEGORIES, ConfigError
from ..plugins.loader import PluginError
from ..providers.base import ProviderError
from ..rag.index import RagError
from ..secrets import SecretError
from ..speech.stt import STTError, whisper_available
from ..speech.tts import TTSError, detect_backend, synthesize_bytes
from ..tools.reminders import format_due, parse_due

MAX_JSON_BYTES = 1_000_000
MAX_AUDIO_BYTES = 25_000_000

CSP = (
    "default-src 'self'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'"
)

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
    ".txt": "text/plain; charset=utf-8",
}

_ID = r"([A-Za-z0-9_\-]{1,64})"
_ROUTES: list[tuple[str, tuple[str, ...], str]] = [
    (r"/api/health", ("GET",), "_health"),
    (r"/api/status", ("GET",), "_status"),
    (r"/api/settings", ("GET",), "_get_settings"),
    (r"/api/settings", ("PUT",), "_put_settings"),
    (r"/api/models", ("GET",), "_models"),
    (r"/api/models/select", ("POST",), "_models_select"),
    (r"/api/models/unload", ("POST",), "_models_unload"),
    (r"/api/conversations", ("GET",), "_list_conversations"),
    (r"/api/conversations", ("POST",), "_create_conversation"),
    (r"/api/conversations/" + _ID, ("GET",), "_get_conversation"),
    (r"/api/conversations/" + _ID, ("PATCH",), "_rename_conversation"),
    (r"/api/conversations/" + _ID, ("DELETE",), "_delete_conversation"),
    (r"/api/chat", ("POST",), "_chat"),
    (r"/api/tasks", ("GET",), "_list_tasks"),
    (r"/api/tasks/" + _ID + r"/(approve|deny|cancel)", ("POST",), "_task_action"),
    (r"/api/executions", ("GET",), "_list_executions"),
    (r"/api/reminders", ("GET",), "_list_reminders"),
    (r"/api/reminders", ("POST",), "_add_reminder"),
    (r"/api/reminders/" + _ID + r"/complete", ("POST",), "_complete_reminder"),
    (r"/api/reminders/" + _ID, ("DELETE",), "_delete_reminder"),
    (r"/api/documents", ("GET",), "_list_documents"),
    (r"/api/documents", ("DELETE",), "_clear_documents"),
    (r"/api/documents/index", ("POST",), "_index_documents"),
    (r"/api/documents/search", ("POST",), "_search_documents"),
    (r"/api/documents/" + _ID, ("DELETE",), "_delete_document"),
    (r"/api/tools", ("GET",), "_list_tools"),
    (r"/api/permissions", ("GET",), "_get_permissions"),
    (r"/api/secrets", ("GET",), "_list_secrets"),
    (r"/api/secrets/([A-Z][A-Z0-9_]{1,63})", ("PUT",), "_put_secret"),
    (r"/api/secrets/([A-Z][A-Z0-9_]{1,63})", ("DELETE",), "_delete_secret"),
    (r"/api/plugins", ("GET",), "_list_plugins"),
    (r"/api/plugins/([A-Za-z0-9_\-]{1,64})/(load|unload)", ("POST",), "_plugin_action"),
    (r"/api/mcp", ("GET",), "_get_mcp"),
    (r"/api/mcp/reload", ("POST",), "_reload_mcp"),
    (r"/api/speech/status", ("GET",), "_speech_status"),
    (r"/api/speech/transcribe", ("POST",), "_speech_transcribe"),
    (r"/api/speech/tts", ("POST",), "_speech_tts"),
]

_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


class WebAppError(RuntimeError):
    """The web app could not be configured or bound."""


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _is_loopback(host: str) -> bool:
    return (host or "").strip().lower() in _LOOPBACK_HOSTS


def _int_param(query: dict[str, list[str]], name: str, default: int, lo: int, hi: int) -> int:
    raw = (query.get(name) or [""])[0]
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(value, hi))


def _flag_param(query: dict[str, list[str]], name: str) -> bool:
    return (query.get(name) or [""])[0].strip().lower() in ("1", "true", "yes", "on")


class WebApp:
    """Owns the HTTP server for one running IBI instance."""

    def __init__(self, services: Any, *, host: str | None = None, port: int | None = None, token: str | None = None):
        self.services = services
        cfg = services.config.server
        self.host = (host or cfg.host or "127.0.0.1").strip()
        self.port = int(port if port is not None else cfg.port)
        self.allow_remote = bool(cfg.allow_remote) or (not _is_loopback(self.host) and host is not None)
        env_token = os.environ.get("IBI_API_TOKEN", "").strip()
        self._fixed_token = bool(token or cfg.token or env_token)
        self.token = (token or cfg.token or env_token or _secrets.token_urlsafe(24)).strip()
        self.static_dir = Path(__file__).resolve().parent / "static"
        self.started_at = time.time()
        self.shutdown_event = threading.Event()
        self.server: _HTTPServer | None = None
        self._live_server: _HTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._serving = False

    # ------------------------------------------------------------------ info
    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host  # nosec B104  # noqa: S104 - comparison, not a bind
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{self.port}/"

    @property
    def running(self) -> bool:
        return self.server is not None

    def is_origin_allowed(self, origin: str) -> bool:
        origin = (origin or "").strip()
        if not origin or origin == "null":
            return False
        try:
            parsed = urlsplit(origin)
            port = parsed.port
        except ValueError:
            return False
        if parsed.scheme == "chrome-extension" and parsed.netloc:
            return True
        hostname = (parsed.hostname or "").lower()
        return parsed.scheme == "http" and port == self.port and hostname in _LOOPBACK_HOSTS

    # ------------------------------------------------------------- lifecycle
    def bind(self) -> _HTTPServer:
        if not _is_loopback(self.host):
            if not self.allow_remote:
                raise WebAppError(
                    f"Refusing to bind to non-loopback address '{self.host}'. "
                    "Set server.allow_remote=true (and a fixed server.token / IBI_API_TOKEN) if you really want this."
                )
            if not self._fixed_token:
                raise WebAppError(
                    "Binding to a non-loopback address requires a fixed API token: "
                    "set server.token in config.json or the IBI_API_TOKEN environment variable."
                )
        try:
            server = _HTTPServer((self.host.strip("[]"), self.port), IBIRequestHandler, self)
        except OSError as exc:
            raise WebAppError(f"Could not listen on {self.host}:{self.port}: {exc}") from exc
        self.server = server
        self._live_server = server
        self.port = int(server.server_address[1])
        return server

    def start(self, *, background: bool = True) -> None:
        if self._serving:
            return
        # `ibi serve` binds first (to report a busy port early) and then serves on that same socket.
        server = self._live_server if self._live_server is not None else self.bind()
        self._serving = True
        if background:
            self._thread = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.25}, name="ibi-web", daemon=True
            )
            self._thread.start()
        else:
            try:
                server.serve_forever(poll_interval=0.25)
            finally:
                self._serving = False
                self._close_server()

    def stop(self) -> None:
        self.shutdown_event.set()
        server, self._live_server = self._live_server, None
        self.server = None
        serving, self._serving = self._serving, False
        if server is not None:
            if serving:
                # shutdown() blocks until serve_forever() exits, so it is only safe after start().
                try:
                    server.shutdown()
                except Exception:
                    pass
            try:
                server.server_close()
            except Exception:
                pass
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    def _close_server(self) -> None:
        server, self._live_server = self._live_server, None
        self.server = None
        if server is not None:
            try:
                server.server_close()
            except Exception:
                pass


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR allows another process to bind the same port, so keep it off there.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler], app: WebApp):
        self.app = app
        super().__init__(address, handler)


class IBIRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"{APP_NAME}/{__version__}"
    sys_version = ""
    timeout = 60
    server: _HTTPServer  # type: ignore[assignment]

    # ------------------------------------------------------------- plumbing
    def log_message(self, format: str, *args: Any) -> None:
        try:
            self.server.app.services.log.debug("web %s: %s", self.address_string(), format % args)
        except Exception:
            pass

    def log_error(self, format: str, *args: Any) -> None:
        self.log_message("error: " + format, *args)

    @property
    def app(self) -> WebApp:
        return self.server.app

    def _host_ok(self) -> bool:
        app = self.app
        raw = (self.headers.get("Host") or "").strip()
        if not raw:
            return False
        try:
            hostname = (urlsplit("//" + raw).hostname or "").lower()
        except ValueError:
            return False
        if app.allow_remote:
            return True
        return hostname in _LOOPBACK_HOSTS

    def _authorized(self, query: dict[str, list[str]], *, allow_query: bool = False) -> bool:
        supplied = self.headers.get("X-IBI-Token") or ""
        if not supplied and allow_query:
            supplied = (query.get("token") or [""])[0]
        if not supplied:
            return False
        return hmac.compare_digest(supplied.encode("utf-8", "surrogateescape"), self.app.token.encode("utf-8"))

    def _cors_headers(self, origin: str | None = None, *, preflight: bool = False) -> None:
        origin = (self.headers.get("Origin") or "") if origin is None else origin
        if not origin or not self.app.is_origin_allowed(origin):
            return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        if preflight:
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-IBI-Token")
            self.send_header("Access-Control-Max-Age", "600")
            if (self.headers.get("Access-Control-Request-Private-Network") or "").lower() == "true":
                self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        headers = {
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "SAMEORIGIN",
            "Cache-Control": "no-store",
        }
        headers.update(extra or {})
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in headers.items():
            self.send_header(key, value)
        self._cors_headers()
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def _json(self, status: int, payload: Any, extra: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra)

    def _error(self, status: int, message: str) -> None:
        try:
            self._json(status, {"error": message})
        except Exception:
            self.close_connection = True

    def _read_body(self, limit: int) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
                self.close_connection = True
                raise ApiError(411, "Chunked request bodies are not supported; send Content-Length.")
            return b""
        try:
            length = int(raw_length)
        except ValueError:
            self.close_connection = True
            raise ApiError(400, "Invalid Content-Length header.") from None
        if length < 0:
            self.close_connection = True
            raise ApiError(400, "Invalid Content-Length header.")
        if length > limit:
            self.close_connection = True
            raise ApiError(413, f"Request body is too large (limit {limit} bytes).")
        body = self.rfile.read(length) if length else b""
        self._body_pending = False
        if len(body) != length:
            self.close_connection = True
            raise ApiError(400, "Incomplete request body.")
        return body

    def _read_json(self, limit: int = MAX_JSON_BYTES, *, optional: bool = False) -> dict[str, Any]:
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        raw_length = self.headers.get("Content-Length")
        if optional and (raw_length in (None, "0")):
            return {}
        if ctype != "application/json":
            self.close_connection = True
            raise ApiError(415, "Content-Type must be application/json.")
        body = self._read_body(limit)
        if not body.strip():
            return {}
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "Request body is not valid JSON.") from None
        if not isinstance(data, dict):
            raise ApiError(400, "Request body must be a JSON object.")
        return data

    def _optional_json(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length")
        if raw_length in (None, "0"):
            return {}
        return self._read_json(optional=True)

    # --------------------------------------------------------------- verbs
    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def do_OPTIONS(self) -> None:
        try:
            if not self._host_ok():
                raise ApiError(403, "Invalid Host header.")
            origin = self.headers.get("Origin", "")
            if origin and not self.app.is_origin_allowed(origin):
                raise ApiError(403, "Origin not allowed.")
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self._cors_headers(origin, preflight=True)
            self.end_headers()
        except ApiError as exc:
            self._error(exc.status, exc.message)
        except Exception:
            self.close_connection = True

    def _handle(self, method: str) -> None:
        self._body_pending = False
        length = 0
        raw_length = self.headers.get("Content-Length")
        if raw_length is not None:
            try:
                length = int(raw_length)
            except ValueError:
                self.close_connection = True
            else:
                if length < 0:
                    self.close_connection = True
                    length = 0
                else:
                    self._body_pending = length > 0
        try:
            self._dispatch(method)
        except ApiError as exc:
            self._error(exc.status, exc.message)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception:
            try:
                self.app.services.log.exception("Unhandled error in web request %s %s", method, self.path)
            except Exception:
                pass
            self._error(500, "Internal server error.")
        finally:
            self._discard_body(length)

    def _discard_body(self, length: int) -> None:
        """Drain a body the handler never read; otherwise keep-alive would parse it as the next request."""
        if not self._body_pending or self.close_connection:
            return
        if length > MAX_JSON_BYTES:
            self.close_connection = True
            return
        try:
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(remaining)
                if not chunk:
                    break
                remaining -= len(chunk)
        except Exception:
            self.close_connection = True
        self._body_pending = False

    def _dispatch(self, method: str) -> None:
        split = urlsplit(self.path)
        path = split.path
        query = parse_qs(split.query, keep_blank_values=False)
        if not self._host_ok():
            raise ApiError(403, "Invalid Host header.")
        if method == "GET" and path in ("/", "/index.html"):
            self._serve_index()
            return
        if method == "GET" and (path.startswith("/static/") or path == "/favicon.ico"):
            self._serve_static(path)
            return
        if not path.startswith("/api/"):
            raise ApiError(404, "Not found.")
        if path == "/api/events":
            if method != "GET":
                raise ApiError(405, "Method not allowed.")
            if not self._authorized(query, allow_query=True):
                raise ApiError(401, "Missing or invalid API token.")
            self._serve_events()
            return
        if not self._authorized(query):
            raise ApiError(401, "Missing or invalid API token.")
        path_matched = False
        for pattern, methods, name in _ROUTES:
            match = re.fullmatch(pattern, path)
            if match is None:
                continue
            path_matched = True
            if method in methods:
                getattr(self, name)(match, query)
                return
        if path_matched:
            raise ApiError(405, "Method not allowed.")
        raise ApiError(404, "Unknown API endpoint.")

    # -------------------------------------------------------------- static
    def _serve_index(self) -> None:
        template_path = self.app.static_dir / "index.html"
        try:
            template = template_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ApiError(500, f"The web UI files are missing or unreadable: {exc}") from exc
        page = template.replace("{{IBI_TOKEN}}", html.escape(self.app.token, quote=True)).replace(
            "{{IBI_VERSION}}", html.escape(__version__, quote=True)
        )
        self._send(
            200,
            page.encode("utf-8"),
            "text/html; charset=utf-8",
            {"Content-Security-Policy": CSP, "Cache-Control": "no-store"},
        )

    def _serve_static(self, path: str) -> None:
        app = self.app
        rel = "favicon.ico" if path == "/favicon.ico" else path[len("/static/") :]
        root = app.static_dir.resolve()
        try:
            target = (root / rel).resolve()
        except (OSError, ValueError):
            raise ApiError(404, "Not found.") from None
        if root not in target.parents or not target.is_file():
            raise ApiError(404, "Not found.")
        ctype = _CONTENT_TYPES.get(target.suffix.lower())
        if ctype is None:
            raise ApiError(404, "Not found.")
        try:
            data = target.read_bytes()
        except OSError:
            raise ApiError(404, "Not found.") from None
        cache = "public, max-age=300" if target.suffix.lower() in (".png", ".svg", ".ico") else "no-cache"
        self._send(200, data, ctype, {"Cache-Control": cache})

    # ------------------------------------------------------------------ SSE
    def _serve_events(self) -> None:
        app = self.app
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self._cors_headers()
        self.end_headers()
        bus = app.services.bus
        q = bus.subscribe()
        try:
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.flush()
            while not app.shutdown_event.is_set():
                try:
                    event = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                etype = str(event.get("type") or "message").replace("\n", " ")
                payload = json.dumps(event.get("data", {}), ensure_ascii=False, default=str)
                chunk = f"event: {etype}\ndata: {payload}\n\n"
                self.wfile.write(chunk.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
            pass
        finally:
            bus.unsubscribe(q)

    # ------------------------------------------------------------- handlers
    def _health(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        self._json(200, {"ok": True, "app": APP_NAME, "version": __version__, "ts": time.time()})

    def _status(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        cfg = s.config
        backend = detect_backend(cfg)
        stt_ok, stt_detail = whisper_available()
        try:
            conversations = len(s.db.list_conversations(limit=500))
        except Exception:
            conversations = 0
        self._json(
            200,
            {
                "app": APP_NAME,
                "version": __version__,
                "ui": {"theme": cfg.ui.theme},
                "home": str(s.paths.home),
                "workspace": str(s.config.files.workspace),
                "model": s.providers.status(),
                "rag": s.rag.stats(),
                "tasks": s.tasks.stats(),
                "tools": len(s.registry.all()),
                "conversations": conversations,
                "permissions": s.permissions.summary(),
                "features": {
                    "web": cfg.web.enabled,
                    "terminal": cfg.terminal.enabled,
                    "browser": cfg.browser.enabled,
                    "rag": cfg.rag.enabled,
                    "speech": cfg.speech.enabled,
                    "plugins_enabled": list(cfg.plugins.enabled),
                },
                "speech": {
                    "enabled": bool(cfg.speech.enabled),
                    "tts": {
                        "backend": backend,
                        "configured": cfg.speech.tts_backend,
                        "available": backend is not None,
                        "voice": cfg.speech.tts_voice,
                    },
                    "stt": {
                        "configured": cfg.speech.stt_backend,
                        "model": cfg.speech.stt_model,
                        "available": stt_ok,
                        "detail": stt_detail,
                        "language": cfg.speech.stt_language,
                    },
                },
                "mcp": s.mcp.status(),
                "plugins": s.plugins.status(),
                "uptime_sec": int(max(0.0, time.time() - self.app.started_at)),
            },
        )

    # ------------------------------------------------------------- settings
    def _secrets_payload(self) -> list[dict[str, Any]]:
        s = self.app.services
        stored = set(s.secrets.stored_names())
        return [
            {"name": name, "configured": s.secrets.has(name), "stored": name in stored} for name in s.secret_names()
        ]

    def _get_settings(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        self._json(
            200,
            {
                "settings": s.config.sanitized(),
                "home": str(s.paths.home),
                "workspace": str(s.config.files.workspace),
                "secrets": self._secrets_payload(),
                "permission_defaults": dict(DEFAULT_PERMISSION_POLICIES),
                "permission_categories": list(DEFAULT_TOOL_CATEGORIES),
                "api_token": None,
            },
        )

    def _put_settings(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._read_json()
        if isinstance(data.get("server"), dict):
            # Tokens must not end up in config.json through the web API.
            data["server"] = {k: v for k, v in data["server"].items() if k != "token"}
        s = self.app.services
        try:
            sanitized = s.update_settings(data)
        except ConfigError as exc:
            raise ApiError(400, str(exc)) from exc
        if "mcp_servers" in data:
            s.mcp.reload()
        if "plugins" in data:
            s.plugins.reload()
        self._json(200, {"settings": sanitized, "mcp": s.mcp.status(), "plugins": s.plugins.status()})

    # --------------------------------------------------------------- models
    def _models(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        data = s.providers.list_models(force=_flag_param(query, "refresh"))
        self._json(200, {**data, "status": s.providers.status()})

    def _models_select(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._read_json()
        provider, model = data.get("provider"), data.get("model")
        if not isinstance(provider, str) or not isinstance(model, str):
            raise ApiError(400, "'provider' and 'model' must be strings.")
        s = self.app.services
        try:
            selected = s.providers.set_selection(provider.strip(), model.strip())
        except (ValueError, ProviderError) as exc:
            raise ApiError(400, str(exc)) from exc
        s.config.save(paths=s.paths)
        s.bus.publish("model.changed", selected)
        models = s.providers.list_models(force=True)
        self._json(200, {"selected": selected, "models": {**models, "status": s.providers.status()}})

    def _models_unload(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        unloaded: list[str] = []
        errors: list[str] = []
        for provider in s.providers.providers():
            if getattr(provider, "type_name", "") != "ollama":
                continue
            try:
                loaded_now = list(provider.loaded_models())
            except ProviderError as exc:
                errors.append(f"{provider.name}: {exc}")
                continue
            for loaded in loaded_now:
                try:
                    provider.unload(loaded)
                    unloaded.append(loaded)
                except ProviderError as exc:
                    errors.append(f"{provider.name}/{loaded}: {exc}")
        self._json(200, {"unloaded": unloaded, "errors": errors, "status": s.providers.status()})

    # -------------------------------------------------------- conversations
    def _list_conversations(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        limit = _int_param(query, "limit", 100, 1, 500)
        self._json(200, {"conversations": self.app.services.db.list_conversations(limit)})

    def _create_conversation(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._optional_json()
        title = data.get("title") or "New chat"
        if not isinstance(title, str):
            raise ApiError(400, "'title' must be a string.")
        conversation = self.app.services.db.create_conversation(title=title.strip()[:120] or "New chat")
        self._json(201, {"conversation": conversation})

    def _get_conversation(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        db = self.app.services.db
        cid = match.group(1)
        conversation = db.get_conversation(cid)
        if conversation is None:
            raise ApiError(404, "Conversation not found.")
        self._json(200, {"conversation": conversation, "messages": db.list_messages(cid)})

    def _rename_conversation(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._read_json()
        title = data.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ApiError(400, "'title' must be a non-empty string.")
        db = self.app.services.db
        if not db.rename_conversation(match.group(1), title.strip()[:120]):
            raise ApiError(404, "Conversation not found.")
        self._json(200, {"conversation": db.get_conversation(match.group(1))})

    def _delete_conversation(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        if not self.app.services.db.delete_conversation(match.group(1)):
            raise ApiError(404, "Conversation not found.")
        self._json(200, {"deleted": True})

    # ----------------------------------------------------------------- chat
    def _chat(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._read_json()
        text = data.get("text")
        if not isinstance(text, str):
            raise ApiError(400, "'text' must be a string.")
        conv_id = data.get("conversation_id") or None
        if conv_id is not None and not isinstance(conv_id, str):
            raise ApiError(400, "'conversation_id' must be a string.")
        use_router = data.get("use_router", True)
        use_rag = data.get("use_rag", True)
        if not isinstance(use_router, bool) or not isinstance(use_rag, bool):
            raise ApiError(400, "'use_router' and 'use_rag' must be booleans.")
        try:
            response = self.app.services.agent.handle(conv_id, text, use_router=use_router, use_rag=use_rag)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        self._json(200, response.to_dict())

    # ---------------------------------------------------------------- tasks
    def _list_tasks(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        status = (query.get("status") or [""])[0].strip() or None
        limit = _int_param(query, "limit", 50, 1, 200)
        self._json(200, {"tasks": self.app.services.db.list_tasks(status=status, limit=limit)})

    def _task_action(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        task_id, action = match.group(1), match.group(2)
        tasks = self.app.services.tasks
        try:
            if action == "approve":
                task = tasks.approve(task_id)
            elif action == "deny":
                data = self._optional_json()
                reason = data.get("reason") or "Denied by you."
                if not isinstance(reason, str):
                    raise ApiError(400, "'reason' must be a string.")
                task = tasks.deny(task_id, reason.strip()[:300] or "Denied by you.")
            else:
                task = tasks.cancel(task_id)
        except KeyError:
            raise ApiError(404, "Task not found.") from None
        except ValueError as exc:
            raise ApiError(409, str(exc)) from exc
        self._json(200, {"task": task})

    def _list_executions(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        limit = _int_param(query, "limit", 50, 1, 200)
        self._json(200, {"executions": self.app.services.db.list_executions(limit)})

    # ------------------------------------------------------------ reminders
    def _reminder_payload(self, row: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        item["due_label"] = format_due(item.get("due_at"), item.get("due_text") or "")
        return item

    def _list_reminders(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        limit = _int_param(query, "limit", 100, 1, 300)
        rows = self.app.services.db.list_reminders(include_done=_flag_param(query, "include_done"), limit=limit)
        self._json(200, {"reminders": [self._reminder_payload(r) for r in rows]})

    def _add_reminder(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._read_json()
        text = data.get("text")
        due_raw = data.get("due") or ""
        if not isinstance(text, str) or not text.strip():
            raise ApiError(400, "'text' must be a non-empty string.")
        if not isinstance(due_raw, str):
            raise ApiError(400, "'due' must be a string.")
        due_raw = due_raw.strip()
        due_at = None
        if due_raw:
            due_at = parse_due(due_raw)
            if due_at is None:
                raise ApiError(
                    400,
                    f"Could not understand the due time '{due_raw[:60]}'. Try 'in 10 minutes', 'tomorrow 9:00' or '2026-01-05 14:30'.",
                )
        reminder = self.app.services.db.add_reminder(text.strip(), due_at, due_text=due_raw)
        self.app.services.bus.publish("reminders.updated", {})
        self._json(201, {"reminder": self._reminder_payload(reminder)})

    def _complete_reminder(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        try:
            rid = int(match.group(1))
        except ValueError:
            raise ApiError(404, "Reminder not found.") from None
        db = self.app.services.db
        if db.get_reminder(rid) is None:
            raise ApiError(404, "Reminder not found.")
        db.complete_reminder(rid)
        self.app.services.bus.publish("reminders.updated", {})
        self._json(200, {"completed": True})

    def _delete_reminder(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        try:
            rid = int(match.group(1))
        except ValueError:
            raise ApiError(404, "Reminder not found.") from None
        if not self.app.services.db.delete_reminder(rid):
            raise ApiError(404, "Reminder not found.")
        self.app.services.bus.publish("reminders.updated", {})
        self._json(200, {"deleted": True})

    # ------------------------------------------------------------ documents
    def _list_documents(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        rag = self.app.services.rag
        self._json(200, {"stats": rag.stats(), "documents": rag.list_documents()})

    def _index_documents(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._optional_json()
        path = data.get("path")
        if path is not None and not isinstance(path, str):
            raise ApiError(400, "'path' must be a string.")
        s = self.app.services
        try:
            if path and path.strip():
                result = s.rag.index_path(path.strip(), recursive=True, allow_outside=True)
            else:
                result = s.rag.index_roots()
        except RagError as exc:
            raise ApiError(400, str(exc)) from exc
        self._json(200, {"result": result, "stats": s.rag.stats(), "documents": s.rag.list_documents()})

    def _search_documents(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._read_json()
        q = data.get("query")
        if not isinstance(q, str) or not q.strip():
            raise ApiError(400, "'query' must be a non-empty string.")
        top_k = data.get("top_k")
        if top_k is not None and (isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 20):
            raise ApiError(400, "'top_k' must be an integer between 1 and 20.")
        try:
            hits = self.app.services.rag.search(q.strip(), k=top_k)
        except RagError as exc:
            raise ApiError(400, str(exc)) from exc
        self._json(200, {"hits": hits})

    def _delete_document(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        try:
            removed = s.rag.remove_document(match.group(1))
        except RagError as exc:
            raise ApiError(400, str(exc)) from exc
        if not removed:
            raise ApiError(404, "Document not found.")
        self._json(200, {"removed": True, "stats": s.rag.stats(), "documents": s.rag.list_documents()})

    def _clear_documents(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        removed = s.rag.clear()
        self._json(200, {"removed": removed, "stats": s.rag.stats(), "documents": []})

    # ------------------------------------------------------ tools/permissions
    def _list_tools(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        tools = self.app.services.registry.describe()
        for item in tools:
            item["policy"] = self.app.services.permissions.policy_for(
                item["name"], item["category"], item["risk"]
            )
        self._json(200, {"tools": tools})

    def _get_permissions(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        self._json(
            200,
            {
                "summary": s.permissions.summary(),
                "defaults": dict(DEFAULT_PERMISSION_POLICIES),
                "categories": list(DEFAULT_TOOL_CATEGORIES),
                "tools": [
                    {"name": t.name, "category": t.category, "risk": t.risk} for t in s.registry.all()
                ],
            },
        )

    # -------------------------------------------------------------- secrets
    def _list_secrets(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        self._json(200, {"secrets": self._secrets_payload()})

    def _put_secret(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._read_json()
        value = data.get("value")
        if not isinstance(value, str) or not value.strip():
            raise ApiError(400, "'value' must be a non-empty string.")
        try:
            self.app.services.set_secret(match.group(1), value)
        except SecretError as exc:
            raise ApiError(400, str(exc)) from exc
        except OSError as exc:
            raise ApiError(500, f"Could not save the secret: {exc}") from exc
        self._json(200, {"name": match.group(1), "configured": True, "secrets": self._secrets_payload()})

    def _delete_secret(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        try:
            removed = self.app.services.delete_secret(match.group(1))
        except OSError as exc:
            raise ApiError(500, f"Could not update the secret store: {exc}") from exc
        self._json(200, {"name": match.group(1), "removed": removed, "secrets": self._secrets_payload()})

    # ------------------------------------------------------ plugins and MCP
    def _list_plugins(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        self._json(200, {"plugins": s.plugins.status(), "dirs": [str(d) for d in s.plugins.search_dirs()]})

    def _plugin_action(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        name, action = match.group(1), match.group(2)
        s = self.app.services
        enabled = list(s.config.plugins.enabled)
        if action == "load":
            try:
                s.plugins.load(name)
            except PluginError as exc:
                raise ApiError(400, str(exc)) from exc
            if name not in enabled:
                enabled.append(name)
        else:
            s.plugins.unload(name)
            enabled = [n for n in enabled if n != name]
        s.config.plugins.enabled = enabled
        try:
            s.config.save(paths=s.paths)
        except OSError as exc:
            raise ApiError(500, f"Could not save settings: {exc}") from exc
        s.plugins.errors.pop(name, None)
        s.bus.publish("plugins.updated", {"plugins": s.plugins.status()})
        self._json(200, {"plugins": s.plugins.status(), "dirs": [str(d) for d in s.plugins.search_dirs()]})

    def _get_mcp(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        self._json(200, {"servers": self.app.services.mcp.status()})

    def _reload_mcp(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        s = self.app.services
        s.mcp.reload()
        self._json(200, {"servers": s.mcp.status()})

    # --------------------------------------------------------------- speech
    def _speech_status(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        cfg = self.app.services.config
        backend = detect_backend(cfg)
        stt_ok, stt_detail = whisper_available()
        self._json(
            200,
            {
                "enabled": bool(cfg.speech.enabled),
                "tts": {
                    "backend": backend,
                    "configured": cfg.speech.tts_backend,
                    "available": backend is not None,
                    "voice": cfg.speech.tts_voice,
                },
                "stt": {
                    "configured": cfg.speech.stt_backend,
                    "model": cfg.speech.stt_model,
                    "available": stt_ok,
                    "detail": stt_detail,
                    "language": cfg.speech.stt_language,
                },
            },
        )

    def _speech_transcribe(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        raw_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        suffixes = {
            "audio/wav": ".wav",
            "audio/x-wav": ".wav",
            "audio/wave": ".wav",
            "audio/webm": ".webm",
            "audio/ogg": ".ogg",
            "audio/mp4": ".m4a",
            "audio/m4a": ".m4a",
            "audio/x-m4a": ".m4a",
            "audio/mpeg": ".mp3",
            "application/octet-stream": ".webm",
        }
        suffix = suffixes.get(raw_type)
        if suffix is None:
            self.close_connection = True
            raise ApiError(415, "Content-Type must be audio/* or application/octet-stream.")
        body = self._read_body(MAX_AUDIO_BYTES)
        if len(body) < 100:
            raise ApiError(400, "The audio recording is empty.")
        cfg = self.app.services.config
        try:
            result = self.app.services.stt.transcribe_bytes(
                body, suffix=suffix, language=(cfg.speech.stt_language or None)
            )
        except STTError as exc:
            raise ApiError(503, str(exc)) from exc
        self._json(200, result)

    def _speech_tts(self, match: re.Match[str], query: dict[str, list[str]]) -> None:
        data = self._read_json()
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ApiError(400, "'text' must be a non-empty string.")
        try:
            audio = synthesize_bytes(text, self.app.services.config)
        except TTSError as exc:
            raise ApiError(503, str(exc)) from exc
        self._send(200, audio, "audio/wav", {"Content-Disposition": 'inline; filename="ibi-speech.wav"'})
