# MCP (Model Context Protocol)

IBI speaks MCP in both directions:

- **Server:** `ibi mcp serve` exposes IBI's built-in tools to any MCP client over standard input/output (JSON-RPC 2.0, one message per line).
- **Client:** IBI can connect to stdio MCP servers you configure, and their tools become available to the assistant as `mcp_<server>_<tool>`.

> **Testing status:** the server and client are covered by the automated tests using scripted stdio servers and in-process JSON-RPC exchanges. They have **not** been exercised against third-party MCP servers or a third-party MCP client (for example Claude Desktop). If one behaves unexpectedly, please open an issue with the client/server name and the JSON-RPC transcript.

## IBI as an MCP server

```bash
ibi mcp serve
```

The command reads JSON-RPC messages from stdin and writes responses to stdout. Logs go to `<IBI_HOME>/logs/ibi.log` only, so stdout carries nothing but protocol messages. Use `--home DIR` or `IBI_HOME` to point it at a specific IBI home.

### Supported protocol

| Method | Behaviour |
| --- | --- |
| `initialize` | Returns protocol version, `serverInfo` (`ibi`, 0.1.1), `instructions`, and the `tools` capability (`listChanged: false`). Negotiates the version: echoes the client's if it is one of `2025-06-18`, `2025-03-26`, `2024-11-05`, otherwise answers `2024-11-05`. |
| `notifications/initialized` (and any notification without `id`) | Accepted silently; no reply. |
| `ping` | Returns `{}`. |
| `tools/list` | Returns the 32 built-in tools with their JSON Schema `inputSchema` and description. Plugins and configured client-side MCP servers are **not** started by `ibi mcp serve`, so their tools are not listed. |
| `tools/call` | Runs the tool through IBI's registry with `approved=False` (see permissions below). |
| `resources/list`, `prompts/list` | Return empty lists (not supported). |
| anything else | JSON-RPC `-32601` Method not found. |

`tools/call` returns MCP content blocks: `{"content": [{"type": "text", "text": "..."}], "isError": false|true}`. Unknown tools and invalid arguments are reported as JSON-RPC errors (`-32602`); tool failures and refusals are reported as `isError: true` with a text explanation.

### Permissions over MCP

There is no interactive approver in a stdio session, so **a tool whose policy is `ask` is refused**:

```text
'desktop_screenshot' requires interactive approval in IBI (permission policy for 'desktop' is 'ask').
Approve it in the IBI window, or set that policy to 'allow' in IBI settings before using it over MCP.
```

Only tools that resolve to `allow` run — that is, the default-allowed categories (`system`, `web`, `docs`, `reminders`, `files_read`), plus anything you explicitly set to `allow` in Settings → Permissions or with `permissions.overrides`. `deny` tools are refused as usual, and hard limits (workspace paths, URL schemes, size caps, blocklists) still apply.

Think before you allow: the MCP client on the other end decides when to call the tool, and IBI will not show you a prompt. A sensible pattern is to allow read-only tools (`files_read`, `docs_search`, `system_info`, `time_now`, `reminders_*`, `web_search`) and keep `terminal`, `files_write`, `desktop`, `browser`, `mcp` and `plugins` at `ask`/`deny`.

### Registering IBI in an MCP client

Any client that can launch a stdio server works. Point it at the `ibi` executable in your virtual environment (or `python -m ibi`):

```json
{
  "mcpServers": {
    "ibi": {
      "command": "C:\\path\\to\\IBI\\.venv\\Scripts\\python.exe",
      "args": ["-m", "ibi", "mcp", "serve"],
      "env": { "IBI_HOME": "C:\\Users\\you\\AppData\\Roaming\\IBI" }
    }
  }
}
```

On Linux use `/path/to/IBI/.venv/bin/python` (or `/path/to/IBI/.venv/bin/ibi`). Setting `IBI_HOME` is only needed when IBI's default folder differs from what the client process sees. Keep `IBI_API_TOKEN` and provider keys out of the client's `env` block.

## IBI as an MCP client

Add servers under `mcp_servers` in `config.json` (or the Settings → MCP servers section, which lists their state and has a **Restart MCP tools** button):

```json
{
  "mcp_servers": [
    {
      "name": "filesystem",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:\\Users\\me\\notes"],
      "env": { "EXAMPLE_TOKEN": "${EXAMPLE_TOKEN}" },
      "enabled": true,
      "timeout_sec": 30
    }
  ]
}
```

| Key | Required | Meaning |
| --- | --- | --- |
| `name` | yes | `^[A-Za-z0-9][A-Za-z0-9_\-]{0,39}$`. Used in the tool names and status display. |
| `command` | yes | Executable on `PATH` or a full path. A command line with arguments is split with shell-like quoting (`shlex`) if the string is not itself a path or executable. |
| `args` | no | List of arguments appended to the command. |
| `env` | no | Extra environment variables for the child process. Values are strings. `${NAME}` inside a value is replaced with the secret `NAME` from IBI's `.env`/environment; if the secret is not set the server reports which one is missing and does not start. Names must match `^[A-Za-z_][A-Za-z0-9_]*$`. |
| `enabled` | no (default `true`) | Connect at startup. Disabled entries are listed but never launched. |
| `timeout_sec` | no (default `30`) | Per-request timeout in seconds (including `initialize` and `tools/call`). |

### What happens at startup

1. For each enabled server, IBI launches the process and scrubs its environment first: variables whose names look sensitive (`KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PASSWD`, `CREDENTIAL`, `AUTH`) are removed, so an MCP server does not inherit IBI's own secrets. Only the `env` entries you list are added (with `${NAME}` references resolved from the secret store).
2. It performs the MCP handshake (`initialize` with protocol version `2024-11-05`, then `notifications/initialized`) and calls `tools/list`. A server that negotiates a newer version is followed.
3. Each remote tool is registered in IBI's registry as **`mcp_<server>_<tool>`** (non-alphanumeric characters become `_`; overlong names are truncated with a hash; a name collision with another tool adds a short hash). It is always in category `mcp`, risk `confirm`, source `mcp:<server>`. The remote description becomes the tool description (prefixed `[MCP <server>]`) and the server's `inputSchema` becomes the tool's parameters (non-object schemas are replaced with an empty object schema). The server's annotations are not interpreted.
4. Calls are forwarded as `tools/call` and the text content blocks are returned as the tool result; `isError: true` becomes a failed tool result.
5. On `ibi` shutdown, or `POST /api/mcp/reload` / **Restart MCP tools**, the child processes are stopped and the whole cycle repeats (the registry entries from the old connections are removed first).

Server stderr is read in the background and written to the IBI log at **debug** level (`[mcp:<server>] …`), so it is not in the default log; run a command with `ibi --verbose …` to capture it. A server that fails to start, times out or dies is shown as `not connected` with the error (in `ibi mcp list`, in Settings → MCP servers and in the log); the other servers and IBI itself keep working. Requests made while a server has died return a clear tool error; restart the tools from the UI or restart IBI to reconnect.

### Permissions and tool selection

MCP tools are in category `mcp`, so by default every call needs your approval (the same approval flow as any other `ask` tool). Override per tool when you trust a server:

```json
{ "permissions": { "overrides": { "mcp_filesystem_list_directory": "allow" } } }
```

Because MCP tools are selected by keyword like every other tool, the server's tool descriptions matter: IBI sends at most `model.max_tools_per_prompt` tool schemas to the model per step. A server that exposes dozens of tools will not flood the prompt, but only the tools whose descriptions match the request (plus always-considered base tools) are offered.

To turn MCP client support off entirely, disable or remove all `mcp_servers` entries (the manager starts nothing when the list is empty).

### CLI

```bash
ibi mcp list          # name: connected|not connected|disabled, N tool(s), and any error
ibi mcp list --json   # machine-readable status
```

### Client limitations

- Only **stdio** transport is supported. Servers that require HTTP/SSE transport or OAuth flows are not supported yet.
- Only tools are consumed. MCP resources, prompts, sampling and notifications (beyond ignoring them) are not implemented.
- The client advertises protocol version `2024-11-05` and accepts whatever version the server negotiates in its `initialize` result.
- There is no per-server environment UI; `env` is edited in `config.json`.
