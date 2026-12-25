"""Minimal JSON-RPC 2.0 / MCP message helpers (newline-delimited JSON over stdio)."""

from __future__ import annotations

import json
from typing import Any

# Version advertised by the built-in IBI server; the client asks for the
# broadly supported 2024-11-05 baseline so both old and new servers answer.
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
CLIENT_PROTOCOL_VERSION = "2024-11-05"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class JsonRpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def encode_message(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


def parse_message(line: str | bytes) -> dict[str, Any]:
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    try:
        data = json.loads(line)
    except (json.JSONDecodeError, TypeError) as exc:
        raise JsonRpcError(PARSE_ERROR, f"Invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise JsonRpcError(INVALID_REQUEST, "A JSON-RPC message must be an object.")
    if data.get("jsonrpc") != "2.0":
        raise JsonRpcError(INVALID_REQUEST, 'Field "jsonrpc" must be "2.0".')
    if "method" in data and not isinstance(data["method"], str):
        raise JsonRpcError(INVALID_REQUEST, 'Field "method" must be a string.')
    if "method" not in data and "result" not in data and "error" not in data:
        raise JsonRpcError(INVALID_REQUEST, "Message has neither method nor result/error.")
    return data


def make_request(request_id: int | str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def make_notification(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    return message


def make_result(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def make_error(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": int(code), "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def negotiate_version(requested: Any) -> str:
    return requested if requested in SUPPORTED_VERSIONS else CLIENT_PROTOCOL_VERSION
