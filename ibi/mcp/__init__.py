"""Model Context Protocol: built-in server (stdio) and client manager for external servers."""

from .client import MCPClient, MCPClientError
from .manager import MCPManager, tool_name_for
from .protocol import (
    CLIENT_PROTOCOL_VERSION,
    SUPPORTED_VERSIONS,
    JsonRpcError,
    encode_message,
    make_error,
    make_notification,
    make_request,
    make_result,
    negotiate_version,
    parse_message,
)
from .server import MCPServer

__all__ = [
    "CLIENT_PROTOCOL_VERSION",
    "SUPPORTED_VERSIONS",
    "JsonRpcError",
    "MCPClient",
    "MCPClientError",
    "MCPManager",
    "MCPServer",
    "encode_message",
    "make_error",
    "make_notification",
    "make_request",
    "make_result",
    "negotiate_version",
    "parse_message",
    "tool_name_for",
]
