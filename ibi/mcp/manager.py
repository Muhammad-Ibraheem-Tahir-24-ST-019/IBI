"""MCP manager: starts configured external servers and exposes their tools to the agent."""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from ..config import MCPServerConfig
from ..core.tools import TOOL_NAME_RE, ToolContext, ToolSpec
from .client import MCPClient, MCPClientError

_SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,39}$")


def tool_name_for(server: str, tool: str) -> str:
    safe_server = re.sub(r"[^A-Za-z0-9_]+", "_", server).strip("_") or "server"
    safe_tool = re.sub(r"[^A-Za-z0-9_]+", "_", tool).strip("_") or "tool"
    name = f"mcp_{safe_server}_{safe_tool}"
    if len(name) > 60:
        digest = hashlib.sha256(f"{server}:{tool}".encode()).hexdigest()[:6]
        name = f"{name[:53]}_{digest}"
    if not TOOL_NAME_RE.match(name):
        name = f"mcp_tool_{hashlib.sha256(f'{server}:{tool}'.encode()).hexdigest()[:10]}"
    return name


def _result_text(result: dict[str, Any]) -> str:
    content = result.get("content")
    parts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(f"[{item.get('type', 'non-text')} content omitted]")
    if not parts and isinstance(result.get("structuredContent"), dict):
        import json

        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False)[:8000])
    return "\n".join(p for p in parts if p).strip()


def _make_handler(client: MCPClient, remote_name: str, server: str, log: logging.Logger):
    def handler(args: dict[str, Any], ctx: ToolContext) -> Any:
        ctx.check_cancel()
        result = client.call_tool(remote_name, args)
        text = _result_text(result)
        if result.get("isError"):
            return {"ok": False, "error": text or f"MCP tool '{remote_name}' reported an error."}
        return text or "Done."

    return handler


class MCPManager:
    def __init__(self, services: Any, logger: logging.Logger | None = None):
        self.services = services
        self.log = logger or logging.getLogger("ibi.mcp")
        self.clients: dict[str, MCPClient] = {}
        self.errors: dict[str, str] = {}
        self.tool_counts: dict[str, int] = {}

    # -------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.stop(publish=False)
        for cfg in self.services.config.mcp_servers:
            if not cfg.enabled or not (cfg.command or "").strip():
                continue
            try:
                self.connect(cfg)
            except Exception as exc:
                self.errors[cfg.name or "(unnamed)"] = str(exc)
                self.log.warning("MCP server '%s' is unavailable: %s", cfg.name or "(unnamed)", exc)
        self._publish()

    def connect(self, cfg: MCPServerConfig) -> list[str]:
        name = (cfg.name or "").strip()
        if not _SERVER_NAME_RE.match(name):
            raise MCPClientError("MCP servers need a name of 1-40 letters, digits, '-' or '_'.")
        if name in self.clients:
            self.disconnect(name)
        client = MCPClient(cfg, secrets=self.services.secrets, logger=self.log)
        client.start()
        try:
            client.initialize()
            tools = client.list_tools()
        except Exception:
            client.stop()
            raise
        registry = self.services.registry
        registered: list[str] = []
        for tool in tools:
            remote_name = str(tool["name"])
            schema = tool.get("inputSchema")
            if not isinstance(schema, dict) or schema.get("type") != "object":
                schema = {"type": "object", "properties": {}}
            schema = {**schema, "type": "object", "properties": schema.get("properties") or {}}
            local_name = tool_name_for(name, remote_name)
            existing = registry.get(local_name)
            if existing is not None and existing.source != f"mcp:{name}":
                local_name = tool_name_for(f"{name}_{hashlib.sha256(remote_name.encode()).hexdigest()[:4]}", remote_name)
            description = f"[MCP {name}] {tool.get('description') or remote_name}"[:500]
            keywords = tuple(w for w in re.split(r"[^a-zA-Z0-9]+", f"{remote_name} {name}".lower()) if len(w) >= 2)
            spec = ToolSpec(
                name=local_name,
                description=description,
                parameters=schema,
                handler=_make_handler(client, remote_name, name, self.log),
                category="mcp",
                risk="confirm",
                source=f"mcp:{name}",
                keywords=keywords[:20],
            )
            registry.register(spec, replace=True)
            registered.append(local_name)
        self.clients[name] = client
        self.tool_counts[name] = len(registered)
        self.errors.pop(name, None)
        self.log.info("MCP server '%s' connected (%d tool(s)).", name, len(registered))
        self._publish()
        return registered

    def disconnect(self, name: str) -> bool:
        client = self.clients.pop(name, None)
        if client is None:
            return False
        try:
            client.stop()
        finally:
            self.services.registry.unregister_source(f"mcp:{name}")
            self.tool_counts.pop(name, None)
        self._publish()
        return True

    def stop(self, publish: bool = True) -> None:
        for name in list(self.clients):
            self.disconnect(name)
        self.errors.clear()
        if publish:
            self._publish()

    def _publish(self) -> None:
        try:
            self.services.bus.publish("mcp.updated", {"servers": self.status()})
        except Exception:
            pass

    # ----------------------------------------------------------------- status
    def status(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for cfg in self.services.config.mcp_servers:
            name = (cfg.name or "").strip()
            if not name:
                continue
            client = self.clients.get(name)
            out.append(
                {
                    "name": name,
                    "enabled": bool(cfg.enabled),
                    "command": cfg.command,
                    "args": list(cfg.args),
                    "connected": bool(client is not None and client.running),
                    "tools": self.tool_counts.get(name, 0),
                    "error": self.errors.get(name, ""),
                    "server_info": client.server_info if client is not None else {},
                }
            )
        return out
