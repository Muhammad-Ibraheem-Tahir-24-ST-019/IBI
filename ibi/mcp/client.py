"""MCP client: connects to external MCP servers over stdio (newline-delimited JSON-RPC)."""

from __future__ import annotations

import logging
import os
import queue
import re
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .. import __version__
from ..config import MCPServerConfig
from ..secrets import SecretStore, scrub_env
from .protocol import (
    CLIENT_PROTOCOL_VERSION,
    METHOD_NOT_FOUND,
    JsonRpcError,
    encode_message,
    make_error,
    make_notification,
    make_request,
    parse_message,
)

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ENV_REF_RE = re.compile(r"\$\{([A-Z][A-Z0-9_]{1,63})\}")


class MCPClientError(RuntimeError):
    """An MCP server could not be started or returned an error."""


class MCPClient:
    def __init__(self, cfg: MCPServerConfig, secrets: SecretStore | None = None, logger: logging.Logger | None = None):
        self.cfg = cfg
        self.secrets = secrets
        self.log = logger or logging.getLogger("ibi.mcp.client")
        self._proc: subprocess.Popen[str] | None = None
        self._inbox: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.RLock()
        self._next_id = 0
        self._server_info: dict[str, Any] = {}
        self._capabilities: dict[str, Any] = {}
        self.protocol_version = CLIENT_PROTOCOL_VERSION

    # -------------------------------------------------------------- lifecycle
    @property
    def name(self) -> str:
        return self.cfg.name

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def server_info(self) -> dict[str, Any]:
        return dict(self._server_info)

    def _build_argv(self) -> list[str]:
        command = (self.cfg.command or "").strip()
        if not command:
            raise MCPClientError(f"MCP server '{self.cfg.name}' has no command configured.")
        if Path(command).exists() or shutil.which(command):
            argv = [command]
        else:
            argv = shlex.split(command, posix=(os.name != "nt"))
            if os.name == "nt":
                # shlex in non-POSIX mode keeps surrounding quotes, which subprocess would pass on literally.
                argv = [t[1:-1] if len(t) >= 2 and t[0] == t[-1] == '"' else t for t in argv]
            if not argv:
                raise MCPClientError(f"MCP server '{self.cfg.name}' has an empty command.")
        return argv + [str(a) for a in self.cfg.args]

    def _resolve_env(self) -> dict[str, str]:
        env = scrub_env()
        for key, value in (self.cfg.env or {}).items():
            if not _ENV_NAME_RE.match(key):
                raise MCPClientError(f"Invalid environment variable name '{key}' for MCP server '{self.cfg.name}'.")
            env[key] = _ENV_REF_RE.sub(lambda m: self._resolve_ref(m.group(1)), str(value))
        return env

    def _resolve_ref(self, name: str) -> str:
        value = self.secrets.get(name) if self.secrets is not None else ""
        value = value or os.environ.get(name, "")
        if not value:
            raise MCPClientError(
                f"MCP server '{self.cfg.name}' needs the secret '{name}', which is not set. "
                "Add it under Settings → API keys (stored in the local .env file) or in the environment."
            )
        return value

    def start(self) -> None:
        if self.running:
            return
        argv = self._build_argv()
        try:
            self._proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=self._resolve_env(),
            )
        except OSError as exc:
            raise MCPClientError(f"Could not start MCP server '{self.cfg.name}' ({argv[0]}): {exc}") from exc
        self._inbox = queue.Queue()
        threading.Thread(target=self._read_stdout, daemon=True, name=f"mcp-{self.cfg.name}-out").start()
        threading.Thread(target=self._read_stderr, daemon=True, name=f"mcp-{self.cfg.name}-err").start()

    def _read_stdout(self) -> None:
        proc = self._proc
        try:
            if proc is not None and proc.stdout is not None:
                for line in proc.stdout:
                    self._inbox.put(line)
        except (OSError, ValueError):
            pass
        finally:
            self._inbox.put(None)

    def _read_stderr(self) -> None:
        proc = self._proc
        try:
            if proc is not None and proc.stderr is not None:
                for line in proc.stderr:
                    text = line.strip()
                    if text:
                        self.log.debug("[mcp:%s] %s", self.cfg.name, text[:400])
        except (OSError, ValueError):
            pass

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()

    # ------------------------------------------------------------- JSON-RPC
    def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise MCPClientError(f"MCP server '{self.cfg.name}' is not running.")
        try:
            proc.stdin.write(encode_message(message) + "\n")
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise MCPClientError(f"Could not write to MCP server '{self.cfg.name}': {exc}") from exc

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._send(make_notification(method, params))

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        timeout = float(timeout or self.cfg.timeout_sec)
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            self._send(make_request(request_id, method, params))
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MCPClientError(f"MCP server '{self.cfg.name}' did not answer '{method}' within {timeout:g}s.")
                try:
                    line = self._inbox.get(timeout=remaining)
                except queue.Empty:
                    raise MCPClientError(
                        f"MCP server '{self.cfg.name}' did not answer '{method}' within {timeout:g}s."
                    ) from None
                if line is None:
                    code = self._proc.poll() if self._proc is not None else None
                    raise MCPClientError(f"MCP server '{self.cfg.name}' closed its output (exit code {code}).")
                try:
                    message = parse_message(line)
                except JsonRpcError:
                    self.log.debug("[mcp:%s] ignoring non-protocol output: %s", self.cfg.name, line.strip()[:200])
                    continue
                if "method" in message and "id" in message:
                    # Server-to-client request; IBI supports no client capabilities, so refuse politely.
                    self._send(make_error(message["id"], METHOD_NOT_FOUND, f"Method not supported by IBI: {message['method']}"))
                    continue
                if "method" in message:
                    continue  # notification from the server (logging, progress, ...)
                if message.get("id") != request_id:
                    continue  # stale response from an earlier timed-out request
                if "error" in message:
                    error = message["error"] if isinstance(message["error"], dict) else {}
                    raise MCPClientError(
                        f"{self.cfg.name}: {error.get('message', 'unknown error')} (code {error.get('code')})"
                    )
                return message.get("result")

    # ----------------------------------------------------------- MCP methods
    def initialize(self) -> dict[str, Any]:
        result = self.request(
            "initialize",
            {
                "protocolVersion": CLIENT_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "ibi", "version": __version__},
            },
        )
        if not isinstance(result, dict):
            raise MCPClientError(f"MCP server '{self.cfg.name}' returned an invalid initialize result.")
        self._server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        self._capabilities = result.get("capabilities") if isinstance(result.get("capabilities"), dict) else {}
        self.protocol_version = str(result.get("protocolVersion") or CLIENT_PROTOCOL_VERSION)
        self.notify("notifications/initialized")
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(20):
            result = self.request("tools/list", {"cursor": cursor} if cursor else None)
            if not isinstance(result, dict):
                break
            page = result.get("tools") or []
            if isinstance(page, list):
                tools.extend(t for t in page if isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"])
            next_cursor = result.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
        return tools[:300]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        result = self.request("tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout)
        if not isinstance(result, dict):
            return {"content": [], "isError": False}
        return result

    def ping(self, timeout: float = 5.0) -> bool:
        try:
            self.request("ping", timeout=timeout)
            return True
        except MCPClientError:
            return False
