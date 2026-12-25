"""Built-in MCP server: exposes IBI's tools to other MCP clients over stdio (``ibi mcp serve``)."""

from __future__ import annotations

import logging
import sys
from typing import Any, TextIO

from .. import __version__
from ..core.tools import ToolContext
from .protocol import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    JsonRpcError,
    encode_message,
    make_error,
    make_result,
    negotiate_version,
    parse_message,
)

APPROVAL_REFUSED = (
    "'{tool}' requires interactive approval in IBI (permission policy for '{category}' is 'ask'). "
    "Approve it in the IBI window, or set that policy to 'allow' in IBI settings before using it over MCP."
)


class MCPServer:
    """Handles MCP requests on top of the local Services container.

    Approval model: tools that would normally ask the user are *refused* over MCP,
    because a remote MCP client cannot answer IBI's approval prompt. Only tools
    whose permission policy is ``allow`` run.
    """

    def __init__(self, services: Any, logger: logging.Logger | None = None):
        self.services = services
        self.log = logger or logging.getLogger("ibi.mcp.server")
        self.server_info = {"name": "ibi", "version": __version__}

    def _list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": spec.name, "description": spec.description, "inputSchema": spec.parameters}
            for spec in self.services.registry.all()
        ]

    def _call_tool(self, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise JsonRpcError(INVALID_PARAMS, "params must be an object.")
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not name:
            raise JsonRpcError(INVALID_PARAMS, "A tool name is required.")
        spec = self.services.registry.get(name)
        if spec is None:
            raise JsonRpcError(INVALID_PARAMS, f"Unknown tool: {name}")
        if not isinstance(arguments, dict):
            return {"content": [{"type": "text", "text": "Error: arguments must be an object."}], "isError": True}
        ctx = ToolContext(
            config=self.services.config,
            db=self.services.db,
            permissions=self.services.permissions,
            bus=self.services.bus,
            services=self.services,
            approved=False,
            logger=logging.getLogger("ibi.mcp.server"),
        )
        result = self.services.registry.execute(name, arguments, ctx, approved=False)
        if result.decision == "approval_required":
            text = APPROVAL_REFUSED.format(tool=name, category=spec.category)
            return {"content": [{"type": "text", "text": text}], "isError": True}
        if result.ok:
            return {"content": [{"type": "text", "text": result.output or "Done."}], "isError": False}
        return {"content": [{"type": "text", "text": f"Error: {result.error or 'tool failed'}"}], "isError": True}

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        if "method" not in message:
            return None  # responses from the client are ignored
        request_id = message.get("id")
        if request_id is None:
            return None  # notifications (e.g. notifications/initialized) need no reply
        method = message["method"]
        params = message.get("params") or {}
        try:
            if method == "initialize":
                requested = params.get("protocolVersion") if isinstance(params, dict) else None
                result: Any = {
                    "protocolVersion": negotiate_version(requested),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": self.server_info,
                    "instructions": (
                        "IBI local assistant tools. Actions that IBI's permission policy marks as 'ask' are refused "
                        "over MCP and must be approved in the IBI window first."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self._list_tools()}
            elif method == "tools/call":
                result = self._call_tool(params)
            elif method == "resources/list":
                result = {"resources": []}
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                return make_error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}")
            return make_result(request_id, result)
        except JsonRpcError as exc:
            return make_error(request_id, exc.code, str(exc), exc.data)
        except Exception as exc:
            self.log.exception("Error handling MCP method %s", method)
            return make_error(request_id, INTERNAL_ERROR, f"Internal error: {exc}")

    def serve(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        self.log.info("IBI MCP server listening on stdio (%d tools).", len(self._list_tools()))
        for raw in stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                message = parse_message(line)
            except JsonRpcError as exc:
                stdout.write(encode_message(make_error(None, exc.code, str(exc))) + "\n")
                stdout.flush()
                continue
            response = self.handle_message(message)
            if response is not None:
                stdout.write(encode_message(response) + "\n")
                stdout.flush()
        return 0
