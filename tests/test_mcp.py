"""MCP: JSON-RPC protocol helpers, IBI's stdio server, the stdio client and the server manager."""

from __future__ import annotations

import io
import json
import sys
import textwrap
import time
from pathlib import Path

import pytest

from ibi import __version__
from ibi.config import MCPServerConfig
from ibi.core.tools import ToolContext, ToolSpec
from ibi.mcp.client import MCPClient, MCPClientError
from ibi.mcp.manager import tool_name_for
from ibi.mcp.protocol import (
    CLIENT_PROTOCOL_VERSION,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    JsonRpcError,
    encode_message,
    make_error,
    make_notification,
    make_request,
    make_result,
    negotiate_version,
    parse_message,
)
from ibi.mcp.server import APPROVAL_REFUSED, MCPServer
from ibi.secrets import SecretStore

REPO_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def ctx_for(services, *, approved: bool = False) -> ToolContext:
    return ToolContext(
        config=services.config,
        db=services.db,
        permissions=services.permissions,
        bus=services.bus,
        services=services,
        approved=approved,
    )


def request(req_id, method, params=None):
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params if params is not None else {}}


def write_script(path: Path, source: str) -> Path:
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


FAKE_SERVER_SOURCE = """
    import json
    import os
    import sys

    def send(obj):
        sys.stdout.write(json.dumps(obj) + "\\n")
        sys.stdout.flush()

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        method = msg.get("method")
        if "id" not in msg or msg["id"] is None:
            continue  # notification
        rid = msg["id"]
        if method == "initialize":
            result = {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake", "version": "9.9"},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {
                "tools": [
                    {"name": "echo", "description": "Echo text back", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
                    {"name": "envcheck", "description": "Report inherited environment", "inputSchema": {"type": "object", "properties": {}}},
                    {"name": "fail", "description": "Always fails", "inputSchema": {"type": "object", "properties": {}}},
                    {"name": "picture", "description": "Returns an image", "inputSchema": {"type": "object", "properties": {}}},
                    {"name": "structured", "description": "Returns structured content only", "inputSchema": "not-a-schema"},
                ]
            }
        elif method == "tools/call":
            name = msg["params"]["name"]
            args = msg["params"].get("arguments") or {}
            if name == "echo":
                sys.stdout.write("this line is not protocol output\\n")
                sys.stdout.flush()
                send({"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "noise"}})
                result = {"content": [{"type": "text", "text": "echo: " + str(args.get("text", ""))}], "isError": False}
            elif name == "envcheck":
                leak = "yes" if "OPENAI_API_KEY" in os.environ else "no"
                result = {"content": [{"type": "text", "text": f"leak={leak} token={os.environ.get('FAKE_TOKEN', '')}"}]}
            elif name == "fail":
                result = {"content": [{"type": "text", "text": "boom"}], "isError": True}
            elif name == "picture":
                result = {"content": [{"type": "image", "data": "aGVsbG8="}], "isError": False}
            else:
                result = {"structuredContent": {"structured": True}}
        else:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found: " + str(method)}})
            continue
        send({"jsonrpc": "2.0", "id": rid, "result": result})
"""

HANG_SERVER_SOURCE = """
    import json
    import sys

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        if msg.get("method") == "initialize":
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0",
                "id": msg["id"],
                "result": {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "hang"}},
            }) + "\\n")
            sys.stdout.flush()
        # Everything else is deliberately ignored.
"""

CRASH_SERVER_SOURCE = """
    import sys

    sys.exit(3)
"""


# --------------------------------------------------------------------------
# protocol helpers
# --------------------------------------------------------------------------
def test_protocol_parsing_and_encoding():
    parsed = parse_message('{"jsonrpc": "2.0", "id": 1, "method": "ping"}')
    assert parsed["method"] == "ping"
    assert parse_message(b'{"jsonrpc": "2.0", "id": 2, "result": {}}')["result"] == {}
    assert encode_message({"jsonrpc": "2.0", "id": 1, "result": {}}) == '{"jsonrpc":"2.0","id":1,"result":{}}'

    cases = [
        ("{not json", PARSE_ERROR),
        ("[1, 2, 3]", INVALID_REQUEST),
        ('"just a string"', INVALID_REQUEST),
        ('{"id": 1, "method": "ping"}', INVALID_REQUEST),
        ('{"jsonrpc": "1.0", "id": 1, "method": "ping"}', INVALID_REQUEST),
        ('{"jsonrpc": "2.0", "id": 1, "method": 5}', INVALID_REQUEST),
        ('{"jsonrpc": "2.0", "id": 1}', INVALID_REQUEST),
    ]
    for raw, code in cases:
        with pytest.raises(JsonRpcError) as exc:
            parse_message(raw)
        assert exc.value.code == code
    with pytest.raises(JsonRpcError) as exc:
        parse_message(None)  # type: ignore[arg-type]
    assert exc.value.code == PARSE_ERROR


def test_protocol_message_builders():
    assert make_request(1, "tools/list") == {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert make_request("a", "tools/call", {"name": "x"})["params"] == {"name": "x"}
    assert make_notification("notifications/initialized") == {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert make_notification("n", {"k": 1})["params"] == {"k": 1}
    assert make_result(7, {"ok": True}) == {"jsonrpc": "2.0", "id": 7, "result": {"ok": True}}
    err = make_error(7, METHOD_NOT_FOUND, "nope", {"detail": 1})
    assert err["error"] == {"code": -32601, "message": "nope", "data": {"detail": 1}}
    assert make_error(None, PARSE_ERROR, "bad")["id"] is None
    assert "data" not in make_error(1, INTERNAL_ERROR, "x")["error"]


def test_protocol_version_negotiation():
    assert negotiate_version("2025-06-18") == "2025-06-18"
    assert negotiate_version("2025-03-26") == "2025-03-26"
    assert negotiate_version("2024-11-05") == "2024-11-05"
    assert negotiate_version("1999-01-01") == CLIENT_PROTOCOL_VERSION
    assert negotiate_version(None) == CLIENT_PROTOCOL_VERSION
    assert negotiate_version(123) == CLIENT_PROTOCOL_VERSION


def test_tool_name_for_sanitizes_and_shortens():
    assert tool_name_for("fake", "echo") == "mcp_fake_echo"
    assert tool_name_for("my-server", "do.thing") == "mcp_my_server_do_thing"
    assert tool_name_for("", "") == "mcp_server_tool"
    long_a = tool_name_for("server", "x" * 80)
    long_b = tool_name_for("server", "y" * 80)
    assert len(long_a) <= 60 and long_a != long_b and long_a.startswith("mcp_server_x")
    assert tool_name_for("server", "same") == tool_name_for("server", "same")
    assert tool_name_for("s" * 50, "t" * 50).startswith("mcp_")


# --------------------------------------------------------------------------
# IBI's built-in MCP server (in-process)
# --------------------------------------------------------------------------
@pytest.fixture
def mcp_server(services):
    return MCPServer(services)


def test_mcp_server_initialize_and_ping(mcp_server):
    reply = mcp_server.handle_message(request(1, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t"}}))
    assert reply["id"] == 1
    result = reply["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"] == {"name": "ibi", "version": __version__}
    assert "ask" in result["instructions"]

    newest = mcp_server.handle_message(request(2, "initialize", {"protocolVersion": "2025-06-18"}))
    assert newest["result"]["protocolVersion"] == "2025-06-18"
    unknown = mcp_server.handle_message(request(3, "initialize", {"protocolVersion": "1999-01-01"}))
    assert unknown["result"]["protocolVersion"] == CLIENT_PROTOCOL_VERSION

    assert mcp_server.handle_message(request(4, "ping")) == {"jsonrpc": "2.0", "id": 4, "result": {}}
    # Notifications and stray responses need no reply.
    assert mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert mcp_server.handle_message({"jsonrpc": "2.0", "id": 9, "result": {}}) is None


def test_mcp_server_lists_tools(mcp_server, services):
    reply = mcp_server.handle_message(request("list-1", "tools/list"))
    tools = reply["result"]["tools"]
    names = [t["name"] for t in tools]
    assert len(tools) == len(services.registry.all())
    assert {"time_now", "terminal_run", "desktop_screenshot", "files_write", "docs_search"} <= set(names)
    time_tool = next(t for t in tools if t["name"] == "time_now")
    assert set(time_tool) == {"name", "description", "inputSchema"}
    assert time_tool["inputSchema"]["type"] == "object"
    assert mcp_server.handle_message(request(2, "resources/list"))["result"] == {"resources": []}
    assert mcp_server.handle_message(request(3, "prompts/list"))["result"] == {"prompts": []}


def test_mcp_server_calls_allowed_tools_and_refuses_approval_tools(mcp_server, services, fake_ollama):
    ok = mcp_server.handle_message(request(1, "tools/call", {"name": "time_now", "arguments": {}}))
    assert ok["result"]["isError"] is False
    assert ok["result"]["content"][0]["text"].startswith("It's ")

    # Anything the permission policy marks as "ask" is refused over MCP; nothing executes.
    refused = mcp_server.handle_message(request(2, "tools/call", {"name": "terminal_run", "arguments": {"command": "echo pwned"}}))
    assert refused["result"]["isError"] is True
    text = refused["result"]["content"][0]["text"]
    assert text == APPROVAL_REFUSED.format(tool="terminal_run", category="terminal")
    assert "requires interactive approval" in text and "terminal" in text
    shot = mcp_server.handle_message(request(3, "tools/call", {"name": "desktop_screenshot", "arguments": {}}))
    assert shot["result"]["isError"] is True and "desktop_screenshot" in shot["result"]["content"][0]["text"]
    assert [e for e in services.db.list_executions() if e["tool"] == "terminal_run" and e["status"] == "ok"] == []
    assert services.db.list_tasks() == []

    # Hard-denied arguments are still rejected even over MCP.
    blocked = mcp_server.handle_message(request(4, "tools/call", {"name": "terminal_run", "arguments": {"command": "rm -rf /"}}))
    assert blocked["result"]["isError"] is True and "Blocked for safety" in blocked["result"]["content"][0]["text"]

    # If the user explicitly switches the policy to allow, the tool becomes callable over MCP.
    services.config.permissions.policies["terminal"] = "allow"
    allowed = mcp_server.handle_message(request(5, "tools/call", {"name": "terminal_run", "arguments": {"command": "echo mcp-ok"}}))
    assert allowed["result"]["isError"] is False and "mcp-ok" in allowed["result"]["content"][0]["text"]
    services.config.permissions.policies["terminal"] = "deny"
    denied = mcp_server.handle_message(request(6, "tools/call", {"name": "terminal_run", "arguments": {"command": "echo nope"}}))
    assert denied["result"]["isError"] is True and "disabled in Settings" in denied["result"]["content"][0]["text"]
    services.config.permissions.policies["terminal"] = "ask"


def test_mcp_server_error_responses(mcp_server, services):
    unknown_tool = mcp_server.handle_message(request(1, "tools/call", {"name": "no_such_tool", "arguments": {}}))
    assert unknown_tool["error"]["code"] == INVALID_PARAMS and "Unknown tool: no_such_tool" in unknown_tool["error"]["message"]

    no_name = mcp_server.handle_message(request(2, "tools/call", {"arguments": {}}))
    assert no_name["error"]["code"] == INVALID_PARAMS and "tool name" in no_name["error"]["message"]

    bad_params = mcp_server.handle_message(request(3, "tools/call", "not-an-object"))
    assert bad_params["error"]["code"] == INVALID_PARAMS and "params must be an object" in bad_params["error"]["message"]

    bad_args = mcp_server.handle_message(request(4, "tools/call", {"name": "time_now", "arguments": [1, 2]}))
    assert bad_args["result"]["isError"] is True and "arguments must be an object" in bad_args["result"]["content"][0]["text"]

    invalid_args = mcp_server.handle_message(request(5, "tools/call", {"name": "files_read", "arguments": {"path": 123}}))
    assert invalid_args["result"]["isError"] is True and "Invalid arguments" in invalid_args["result"]["content"][0]["text"]

    unknown_method = mcp_server.handle_message(request(6, "resources/read", {"uri": "x"}))
    assert unknown_method["error"]["code"] == METHOD_NOT_FOUND and "resources/read" in unknown_method["error"]["message"]

    def explode(args, ctx):
        raise RuntimeError("kaboom from a tool")

    services.registry.register(ToolSpec(name="explode_now", description="fails", parameters={"type": "object", "properties": {}}, handler=explode))
    failed = mcp_server.handle_message(request(7, "tools/call", {"name": "explode_now", "arguments": {}}))
    assert failed["result"]["isError"] is True and "kaboom from a tool" in failed["result"]["content"][0]["text"]


def test_mcp_server_serve_loop_over_stdio(services):
    stdin = io.StringIO(
        "\n".join(
            [
                json.dumps(request(1, "initialize", {"protocolVersion": "2024-11-05"})),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                "{this is not json",
                "",
                json.dumps(request(2, "ping")),
                json.dumps(request(3, "tools/call", {"name": "time_now", "arguments": {}})),
                json.dumps(request(4, "bogus/method")),
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    assert MCPServer(services).serve(stdin=stdin, stdout=stdout) == 0
    lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert len(lines) == 5  # initialize, parse error, ping, tools/call, bogus method
    assert lines[0]["id"] == 1 and lines[0]["result"]["serverInfo"]["name"] == "ibi"
    assert lines[1]["id"] is None and lines[1]["error"]["code"] == PARSE_ERROR
    assert lines[2] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert lines[3]["result"]["isError"] is False
    assert lines[4]["error"]["code"] == METHOD_NOT_FOUND


def test_cli_mcp_serve_in_a_subprocess(tmp_path):
    home = tmp_path / "mcp-home"
    cfg = MCPServerConfig(
        name="ibi",
        command=sys.executable,
        args=["-m", "ibi", "mcp", "serve"],
        env={"IBI_HOME": str(home), "PYTHONPATH": str(REPO_ROOT)},
        timeout_sec=60,
    )
    client = MCPClient(cfg)
    try:
        client.start()
        info = client.initialize()
        assert info["serverInfo"] == {"name": "ibi", "version": __version__}
        assert client.protocol_version == CLIENT_PROTOCOL_VERSION
        tools = client.list_tools()
        names = {t["name"] for t in tools}
        assert {"time_now", "terminal_run", "desktop_screenshot", "docs_search"} <= names
        assert all(t["inputSchema"]["type"] == "object" for t in tools)
        assert client.ping() is True

        result = client.call_tool("time_now", {})
        assert result["isError"] is False and result["content"][0]["text"].startswith("It's ")

        refused = client.call_tool("terminal_run", {"command": "echo pwned"})
        assert refused["isError"] is True and "requires interactive approval" in refused["content"][0]["text"]

        with pytest.raises(MCPClientError) as exc:
            client.call_tool("no_such_tool", {})
        assert "Unknown tool: no_such_tool" in str(exc.value)
    finally:
        client.stop()
    assert client.running is False
    with pytest.raises(MCPClientError) as exc:
        client.list_tools()
    assert "not running" in str(exc.value)


# --------------------------------------------------------------------------
# MCP client against a scripted server
# --------------------------------------------------------------------------
@pytest.fixture
def fake_server_script(tmp_path):
    return write_script(tmp_path / "fake_mcp_server.py", FAKE_SERVER_SOURCE)


def test_client_lifecycle_and_calls(tmp_path, fake_server_script, monkeypatch):
    monkeypatch.setenv("IBI_TEST_FAKE_TOKEN", "s3cr3t-token")
    cfg = MCPServerConfig(
        name="fake",
        command=sys.executable,
        args=[str(fake_server_script)],
        env={"FAKE_TOKEN": "${IBI_TEST_FAKE_TOKEN}"},
        timeout_sec=20,
    )
    client = MCPClient(cfg, secrets=SecretStore(tmp_path / ".env"))
    try:
        assert client.name == "fake" and client.running is False
        client.start()
        assert client.running is True
        init = client.initialize()
        assert init["serverInfo"] == {"name": "fake", "version": "9.9"}
        assert client.protocol_version == "2025-03-26"  # the fake server counters with its own version
        assert client.server_info == {"name": "fake", "version": "9.9"}

        tools = client.list_tools()
        assert [t["name"] for t in tools] == ["echo", "envcheck", "fail", "picture", "structured"]

        # Non-protocol stdout noise and server notifications are skipped transparently.
        echo = client.call_tool("echo", {"text": "hi"})
        assert echo == {"content": [{"type": "text", "text": "echo: hi"}], "isError": False}
        env = client.call_tool("envcheck", {})
        assert env["content"][0]["text"] == "leak=no token=s3cr3t-token"
        assert client.ping() is True

        with pytest.raises(MCPClientError) as exc:
            client.request("unknown/method", {})
        assert "Method not found: unknown/method (code -32601)" in str(exc.value)
    finally:
        client.stop()
    assert client.running is False


def test_client_timeout_and_crashed_server(tmp_path):
    hang_script = write_script(tmp_path / "hang_mcp_server.py", HANG_SERVER_SOURCE)
    hang_cfg = MCPServerConfig(name="hang", command=sys.executable, args=[str(hang_script)], timeout_sec=20)
    hang = MCPClient(hang_cfg)
    try:
        hang.start()
        assert hang.initialize()["serverInfo"] == {"name": "hang"}
        started = time.perf_counter()
        with pytest.raises(MCPClientError) as exc:
            hang.request("ping", timeout=0.4)
        assert "did not answer 'ping' within 0.4s" in str(exc.value)
        assert time.perf_counter() - started < 5
        assert hang.ping(timeout=0.3) is False
        assert hang.running is True
    finally:
        hang.stop()

    crash_script = write_script(tmp_path / "crash_mcp_server.py", CRASH_SERVER_SOURCE)
    crash_cfg = MCPServerConfig(name="crash", command=sys.executable, args=[str(crash_script)], timeout_sec=20)
    crash = MCPClient(crash_cfg)
    crash.start()
    deadline = time.monotonic() + 10
    while crash.running and time.monotonic() < deadline:
        time.sleep(0.05)
    assert crash.running is False
    with pytest.raises(MCPClientError) as exc:
        crash.list_tools()
    assert "not running" in str(exc.value)
    crash.stop()


def test_client_command_parsing_and_environment_guards(tmp_path, fake_server_script, monkeypatch):
    # A single command string (as typed in settings) is split into argv, with quotes stripped on Windows too.
    cfg = MCPServerConfig(name="quoted", command=f'"{sys.executable}" "{fake_server_script}"')
    client = MCPClient(cfg)
    assert client._build_argv() == [sys.executable, str(fake_server_script)]

    # A direct path or an executable on PATH is used as-is, and args are appended.
    cfg2 = MCPServerConfig(name="direct", command=sys.executable, args=["-c", "print(1)", "--flag"])
    assert MCPClient(cfg2)._build_argv() == [sys.executable, "-c", "print(1)", "--flag"]
    with pytest.raises(MCPClientError) as exc:
        MCPClient(MCPServerConfig(name="empty", command="   "))._build_argv()
    assert "no command" in str(exc.value)

    # Sensitive variables from IBI's own environment are never inherited by MCP child processes.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-parent-secret-value-123")
    monkeypatch.setenv("IBI_TEST_HARMLESS", "keep-me")
    client_env = MCPClient(MCPServerConfig(name="e", command="x"))
    resolved = client_env._resolve_env()
    assert "OPENAI_API_KEY" not in resolved
    assert resolved.get("IBI_TEST_HARMLESS") == "keep-me"
    with pytest.raises(MCPClientError) as exc:
        MCPClient(MCPServerConfig(name="e", command="x", env={"bad-name": "1"}))._resolve_env()
    assert "Invalid environment variable name" in str(exc.value)
    with pytest.raises(MCPClientError) as exc:
        MCPClient(MCPServerConfig(name="e", command="x", env={"EXTRA": "${IBI_TEST_UNSET_SECRET}"}))._resolve_env()
    assert "IBI_TEST_UNSET_SECRET" in str(exc.value) and "not set" in str(exc.value)


# --------------------------------------------------------------------------
# manager
# --------------------------------------------------------------------------
def test_manager_connects_registers_and_disconnects(services, fake_server_script, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-parent-secret-value-123")
    services.secrets.set("IBI_TEST_FAKE_TOKEN", "s3cr3t-token")
    try:
        services.config.mcp_servers = [
            MCPServerConfig(
                name="fake",
                command=sys.executable,
                args=[str(fake_server_script)],
                env={"FAKE_TOKEN": "${IBI_TEST_FAKE_TOKEN}"},
                timeout_sec=20,
            )
        ]
        services.mcp.reload()

        status = services.mcp.status()
        assert len(status) == 1
        entry = status[0]
        assert entry["name"] == "fake" and entry["connected"] is True and entry["tools"] == 5 and entry["error"] == ""
        assert entry["server_info"] == {"name": "fake", "version": "9.9"}
        assert services.mcp.errors == {}
        assert services.mcp.tool_counts == {"fake": 5}

        spec = services.registry.get("mcp_fake_echo")
        assert spec is not None
        assert spec.category == "mcp" and spec.risk == "confirm" and spec.source == "mcp:fake"
        assert spec.description == "[MCP fake] Echo text back"
        assert "echo" in spec.keywords and "fake" in spec.keywords
        assert spec.parameters == {"type": "object", "properties": {"text": {"type": "string"}}}
        assert services.registry.get("mcp_fake_structured").parameters == {"type": "object", "properties": {}}
        assert services.permissions.policy_for("mcp_fake_echo", "mcp", "confirm") == "ask"

        ctx = ctx_for(services)
        blocked = services.registry.execute("mcp_fake_echo", {"text": "hi"}, ctx)
        assert blocked.decision == "approval_required"

        ok = services.registry.execute("mcp_fake_echo", {"text": "hi"}, ctx, approved=True)
        assert ok.ok and ok.decision == "executed" and ok.output == "echo: hi"

        env = services.registry.execute("mcp_fake_envcheck", {}, ctx, approved=True)
        # The child received the resolved secret (and no parent OPENAI_API_KEY), and IBI's output
        # redaction scrubs the secret value before it reaches logs, history or the model.
        assert env.ok and env.output == "leak=no token=[redacted]"

        failed = services.registry.execute("mcp_fake_fail", {}, ctx, approved=True)
        assert not failed.ok and failed.decision == "failed" and failed.error == "boom"

        picture = services.registry.execute("mcp_fake_picture", {}, ctx, approved=True)
        assert picture.ok and picture.output == "[image content omitted]"

        structured = services.registry.execute("mcp_fake_structured", {}, ctx, approved=True)
        assert structured.ok and json.loads(structured.output) == {"structured": True}

        assert services.mcp.disconnect("fake") is True
        assert services.registry.get("mcp_fake_echo") is None
        assert services.mcp.clients == {} and services.mcp.tool_counts == {}
        assert services.mcp.status()[0]["connected"] is False and services.mcp.status()[0]["tools"] == 0
        assert services.mcp.disconnect("fake") is False

        # Reconnecting registers the tools again.
        registered = services.mcp.connect(services.config.mcp_servers[0])
        assert sorted(registered) == ["mcp_fake_echo", "mcp_fake_envcheck", "mcp_fake_fail", "mcp_fake_picture", "mcp_fake_structured"]
    finally:
        services.mcp.stop(publish=False)
        monkeypatch.delenv("IBI_TEST_FAKE_TOKEN", raising=False)


def test_manager_reports_unavailable_servers_without_crashing(services, tmp_path):
    services.config.mcp_servers = [
        MCPServerConfig(name="broken", command="definitely-not-a-real-binary-ibi-xyz"),
        MCPServerConfig(name="needskey", command=sys.executable, args=["-c", "pass"], env={"K": "${IBI_TEST_ABSENT_SECRET}"}),
        MCPServerConfig(name="disabled", command="also-not-real", enabled=False),
        MCPServerConfig(name="", command="whatever"),
    ]
    try:
        services.mcp.reload()  # must not raise
        assert services.mcp.clients == {}
        assert "broken" in services.mcp.errors and "Could not start" in services.mcp.errors["broken"]
        assert "needskey" in services.mcp.errors and "IBI_TEST_ABSENT_SECRET" in services.mcp.errors["needskey"]
        status = {s["name"]: s for s in services.mcp.status()}
        assert set(status) == {"broken", "needskey", "disabled"}
        assert status["broken"]["connected"] is False and status["broken"]["error"]
        assert status["needskey"]["error"] and "needskey" in services.mcp.errors
        assert status["disabled"]["enabled"] is False and status["disabled"]["error"] == ""
        assert [t for t in services.registry.all() if t.category == "mcp"] == []

        with pytest.raises(MCPClientError) as exc:
            services.mcp.connect(MCPServerConfig(name="bad name!", command="x"))
        assert "need a name" in str(exc.value)
    finally:
        services.mcp.stop(publish=False)


def test_manager_handles_name_collisions(services, fake_server_script):
    services.registry.register(
        ToolSpec(
            name="mcp_fake_echo",
            description="pre-existing unrelated tool",
            parameters={"type": "object", "properties": {}},
            handler=lambda args, ctx: "local",
            source="builtin:test",
        )
    )
    services.config.mcp_servers = [
        MCPServerConfig(name="fake", command=sys.executable, args=[str(fake_server_script)], timeout_sec=20)
    ]
    try:
        services.mcp.reload()
        local = services.registry.get("mcp_fake_echo")
        assert local.source == "builtin:test"  # the existing tool is never overwritten by an MCP server
        registered = services.mcp.clients["fake"]
        assert registered.running is True
        mcp_tools = [t for t in services.registry.all() if t.source == "mcp:fake"]
        assert len(mcp_tools) == 5
        echo_tool = next(t for t in mcp_tools if t.name.startswith("mcp_fake_") and "echo" in t.name)
        assert echo_tool.name != "mcp_fake_echo"
        result = services.registry.execute(echo_tool.name, {"text": "renamed"}, ctx_for(services), approved=True)
        assert result.ok and result.output == "echo: renamed"
    finally:
        services.mcp.stop(publish=False)
