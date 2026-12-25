# Architecture

This document describes how IBI is put together, the request and approval flows, and the reasoning behind the main design decisions. It describes IBI 0.1.0.

## Goals and constraints

IBI is designed for a machine with a 5th-generation Intel Core i7, 16 GB DDR3, integrated graphics and no dedicated GPU, running Windows 11 or Linux Mint. That leads to a small set of hard rules:

1. **No heavy dependencies in the core.** Everything outside the standard library is an extra (`speech`, `browser`, `docs`) and is imported lazily the first time the feature is used. `pip install -e .` installs zero third-party packages.
2. **One AI model in memory at a time.** A chat model is loaded by Ollama on demand. Selecting another model unloads the previous one via Ollama's `keep_alive: 0`. Embeddings for RAG are optional and off by default because they would load a second model.
3. **Small prompts and short replies.** History is bounded by message count and characters, tool schemas are capped per step, and defaults are `num_ctx` 4096 / `num_predict` 384.
4. **Side effects are permissioned.** Nothing that changes the machine, the network or the user's files runs without a policy decision. The default policy for side-effecting tools is `ask`.
5. **Local by default.** The server binds to loopback, providers must be loopback while `privacy.local_only` is on, and secrets never enter `config.json`.

## Module map

```text
ibi/
  cli.py                  argparse CLI, one function per subcommand
  services.py             Services: owns every long-lived object (wired once, shared by CLI/web/tests)
  paths.py                IBI_HOME layout (config, db, documents, workspace, plugins, logs, …)
  config.py               dataclass config, validation/normalisation, partial updates, env overrides
  secrets.py              SecretStore (.env file) + environment scrubbing for child processes
  events.py               tiny in-process pub/sub used for SSE and UI refreshes
  db.py                   SQLite (WAL) schema and queries
  reminders.py            reminder scheduler (publishes reminder.due)
  sysinfo.py              CPU/RAM/disk/battery sampling
  logging_setup.py        rotating log file with a redaction filter
  core/
    agent.py              Agent.handle(): router → RAG → LLM → tool loop → approval/queue
    router.py             deterministic, model-free intents (time, reminders, …)
    prompts.py            system prompt and context assembly
    tools.py              ToolSpec, ToolRegistry (validation, selection, execution), ToolContext
    tasks.py              TaskQueue: single worker thread, approvals, cancellation, execution history
  providers/
    base.py               ChatMessage, ChatResult, Provider protocol
    ollama.py             native /api/chat with tools, /api/tags, /api/ps, unload, /api/embed
    openai_compat.py      /chat/completions with tool calling for OpenAI-compatible endpoints
    registry.py           active provider/model, model listing, single-model policy, embeddings
    http.py               stdlib HTTP helper (JSON, streaming lines, errors)
  security/
    permissions.py        PermissionManager: per-category and per-tool decisions
  tools/
    __init__.py           registers the 32 built-in tools
    files.py              files_list/read/search/write/edit, code_outline (workspace-confined)
    docs.py               docs_index / docs_search
    reminders.py          reminders_add / list / complete
    system_tools.py       time_now / system_info
    terminal.py           terminal_run (timeout, scrubbed env, blocklist)
    desktop.py            desktop_*, web_open (via osops.py)
    browser_tools.py      browser_* (Playwright session)
    web.py                web_search, web_fetch, weather_get
  rag/
    extract.py            text extraction: plain text/code, DOCX (zipfile), PDF (pypdf)
    chunker.py            paragraph-aware chunking with overlap
    index.py              RagIndex: scanning, FTS5 indexing, BM25 search, optional embeddings + RRF
  speech/
    stt.py                WhisperSTT (faster-whisper, lazy, CPU int8)
    tts.py                synthesize(): sapi | piper | espeak-ng | none, auto-detection
    wake.py               detect_wake(), record_utterance() (RMS VAD), VoiceLoop
  mcp/
    protocol.py           JSON-RPC 2.0 messages, version negotiation
    server.py             `ibi mcp serve`: expose IBI tools over stdio
    client.py             stdio MCP client (subprocess, env scrubbing, ${SECRET} refs)
    manager.py            connects configured servers, registers their tools as mcp_<server>_<tool>
  plugins/
    api.py                PluginContext.register_tool()
    loader.py             PluginManager: discovery, manifest validation, explicit enable/disable
  web/
    server.py             ThreadingHTTPServer: JSON API, SSE, static UI, auth, security headers
    static/               index.html, styles.css, app.js, icons, manifest (no build step)
  widget.py               Tkinter floating widget (stdlib)
  browser.py              Playwright session wrapper (lazy import, headless Chromium)
  osops.py                cross-platform desktop operations (Win32 ctypes/PowerShell, Linux CLIs)
extension/                Chrome MV3 companion extension ("IBI Companion")
tests/                    pytest suite (unit + integration, fake servers and fake audio)
benchmarks/perf_probe.py  repeatable latency/memory measurements
scripts/                  install_windows.ps1, install_linux.sh
examples/plugins/notes/   example plugin
```

Roughly 10,500 lines of Python in `ibi/`, 4,000 lines of HTML/CSS/JS in the web UI and extension, and about 5,500 lines of tests (270 tests: 268 passed, 2 skipped on Windows).

## Services and process model

`ibi/services.py` has one `Services` class that constructs and wires everything: paths, secrets, config, database, event bus, permission manager, provider registry, RAG index, tool registry, agent, task queue, reminders, MCP manager, plugin manager, browser session and speech objects. The CLI, the web server and the test suite all build a `Services` and use the same code paths.

One IBI instance is one Python process:

- `ibi serve` runs `Services` plus a `ThreadingHTTPServer`. The web UI calls the same `Agent`, task queue and registry that `ibi chat` uses.
- `ibi ask` / `ibi chat` / `ibi voice` run `Services` without the web server.
- Background threads: one task-queue worker (`ibi-task-worker`), one reminder scheduler, one MCP reader thread per connected server, and per-request HTTP handler threads. SQLite is opened with WAL mode and a per-connection lock, so request threads and workers can share it.

## A chat turn

```text
user text
   │
   ├─ Agent.handle(conversation_id, text)
   │     1. store the user message in SQLite
   │     2. deterministic router (core/router.py)
   │          if the intent is recognised → run its tool or reply directly, return
   │          (no LLM involved; this is the millisecond fast path)
   │     3. RAG context (if rag.enabled and rag.auto_context)
   │          search the local index for the question; top passages go into the prompt
   │     4. build messages: system prompt + bounded history + context + question
   │     5. select at most model.max_tools_per_prompt tool schemas by keyword relevance
   │     6. call the active provider (/api/chat for Ollama, /chat/completions for OpenAI-compatible)
   │          stream tokens to the caller (SSE in the web UI)
   │     7. if the model asks for a tool call:
   │          registry.execute(tool, args, approved=False)
   │            → policy "allow"  : run now (validator, handlers, size limits)
   │            → policy "deny"   : refused, result explains why
   │            → policy "ask"    : stop here and create an approval request
   │          allowed results are fed back to the model (up to model.max_tool_steps)
   │          an "ask" result ends the turn with an approval message
   │     8. store the assistant message and return AgentResponse
   │
   └─ web UI / widget / CLI shows the reply, or the approval card for the queued task
```

`AgentResponse` carries the conversation id, the message, the tools used, whether the router answered, timing, and an optional `approval` payload.

### Approvals and the task queue

When a tool needs approval, `Agent` creates a task with `TaskQueue.create_approval()`. The task is stored in the `tasks` table with status `awaiting_approval` and the exact tool name and arguments, and a `task.updated` event is published.

- **Approve** moves the task to `queued`; the worker thread executes the tool through the normal registry (with `approved=True`, so validators and hard denials still apply), writes an `executions` row, sets `done` or `failed`, and appends the tool result to the originating conversation as an assistant message.
- **Deny** sets `denied` with the reason; nothing runs and no execution row is written.
- **Cancel** stops a queued/running task cooperatively (`ToolContext.check_cancel()`).
- On startup `recover_interrupted_tasks()` marks tasks that were running or queued when the process stopped as failed with an explanation, so nothing is silently lost.

In `ibi chat` and `ibi ask`, the CLI can approve inline (with a timeout, `--approval-timeout`). Over MCP (`ibi mcp serve`) there is no interactive approver, so tools whose policy is `ask` are refused with a message explaining how to enable them.

## Permissions

`PermissionManager.decide(tool, category, risk, approved, hard_deny_reason)` is the single decision point:

```text
hard deny from the tool's own validator            → deny   (no policy or approval can override)
tool override (permissions.overrides["terminal_run"]) → that policy
category policy (permissions.policies["terminal"])  → that policy
neither set                                         → "ask" for confirm-risk tools, "allow" for safe ones

policy deny                      → denied
policy allow                     → allowed
policy ask, approved=True        → allowed
policy ask, approved=False       → approval_required (the agent parks the call in the task queue)
```

The `risk` field on a tool (`safe` or `confirm`) only supplies the fallback when a category has no policy; it does not weaken an `ask` or `deny` policy. Built-in defaults: `system`, `web`, `docs`, `reminders`, `files_read` are `allow`; `files_write`, `desktop`, `terminal`, `browser`, `mcp` and `plugins` are `ask`. Independently of policy, the registry and individual tools apply hard limits (paths outside the workspace, destructive terminal commands, blocked URL schemes and SSRF protection) through validators that fail closed. Every decision that reaches the registry is written to `executions`, including denials, with status `denied`. See `docs/permissions.md`.

## Storage

One SQLite file, `<IBI_HOME>/ibi.db`, WAL mode. Tables created by `db.py`:

| Table | Holds |
| --- | --- |
| `conversations`, `messages` | chat history (message `meta` JSON stores tools used, timings, errors, router flag) |
| `tasks` | approval queue and task lifecycle (`queued`, `awaiting_approval`, `running`, `done`, `failed`, `denied`, `cancelled`) |
| `executions` | immutable history of executed tools: tool, args, status, output, error, duration |
| `reminders` | reminder text, due time, status, completion time |
| `documents`, `chunks`, `chunks_fts` | RAG sources, text chunks and the FTS5 index over them |
| `embeddings` | optional vectors per chunk (only when `rag.embeddings` is on) |
| `settings` | small internal key/value state |

Deleting a conversation removes its messages; deleting a document removes its chunks from `chunks` and `chunks_fts`. The schema is created with `CREATE TABLE IF NOT EXISTS`, so new tables appear automatically; there is no column-migration system yet (pre-1.0).

## Providers and the single-model policy

`ProviderRegistry` turns `config.providers` (a list of `{name, type, base_url, api_key_env, enabled, models}`) into provider objects. `type` is `ollama` or `openai_compatible`. API keys are read from `SecretStore` (the `.env` file) or the environment variable named by `api_key_env`; they are never written to `config.json` or returned by the API.

- **Ollama** uses the native API: `/api/chat` (with `tools`, `options.num_ctx`, `options.num_predict`, `keep_alive`), `/api/tags`, `/api/ps`, `/api/generate` with `keep_alive: 0` to unload, and `/api/embed`.
- **OpenAI-compatible** uses `/chat/completions` with `tools` and streams or returns JSON. It is refused when the base URL is not loopback and `privacy.local_only` is true.
- **Switching models** unloads other loaded models that belong to the Ollama provider before selecting the new one, so a 16 GB machine does not end up with two chat models resident.
- **Errors** from providers are classified (unreachable, model missing, timeout, auth, rate limit) and returned as readable messages, stored in the message metadata and shown in the UI.

## Local document search and RAG

`RagIndex` scans configured folders (`rag.roots` plus any path passed to `ibi index` inside them), extracts text (`rag/extract.py`), chunks it with overlap (`rag/chunker.py`) and stores chunks in `documents`/`chunks`/`chunks_fts`. Search is FTS5 `bm25` with a `LIKE` fallback if FTS5 is unavailable. With `rag.embeddings` enabled, chunks are also embedded through the provider and results are fused with reciprocal rank fusion. `docs_index`/`docs_search` expose the same index to the model, and `auto_context` adds the top-k passages for each chat turn.

Safety limits: supported extensions only, skip directories (`.git`, `node_modules`, virtualenvs, build output), `max_file_bytes` per file, `MAX_FILES_PER_RUN`, symlinked or binary files skipped, and paths must be inside configured roots unless explicitly indexed from the CLI.

## Speech

- **STT** (`speech/stt.py`): `WhisperSTT` lazily imports `faster_whisper`, loads the model once (default `tiny.en`, CPU `int8`, configurable thread count), transcribes WAV/other audio files via `av`. It reports clear errors when the extra or model is missing, and `unload()` frees the model.
- **TTS** (`speech/tts.py`): `auto` picks SAPI (PowerShell `System.Speech` on Windows), `piper` (if a model path is configured and the binary is present), or `espeak-ng` (Linux). Output is a WAV file that is played directly (Windows `winsound`, else an OS player) or returned to the browser.
- **Voice loop** (`speech/wake.py`): `record_utterance()` captures 16 kHz mono frames through `sounddevice`, uses an RMS threshold as a simple VAD, stops on silence or `max_record_sec`, and returns WAV bytes. `VoiceLoop.run_forever()` listens for a wake word (`detect_wake`, whole-word match on the transcript), strips it, sends the remainder to the agent, speaks the reply, and keeps the conversation id. `ibi voice` wires this to the CLI.

## Browser automation

`browser.py` wraps Playwright's Chromium in a dedicated background thread (Playwright's sync API is not thread-safe, so calls are marshalled to that thread with a timeout). `browser_tools.py` exposes `browser_open/read/click/type/press/scroll/links/screenshot`. Only `http(s)` URLs are allowed. Screenshots go to `<IBI_HOME>/screenshots`. If Playwright or Chromium is missing, the tool returns the exact install command instead of a traceback. `browser.enabled` turns the whole category off.

## Desktop and terminal

`osops.py` implements desktop operations per platform: Windows via `ctypes` Win32 calls and PowerShell (volume, brightness via WMI, media keys, typing, screenshots from the .NET drawing API, launching apps through the shell), Linux via `amixer`/`pactl`, `brightnessctl`, `playerctl`, `xdotool` and common screenshot tools. `desktop.py` registers the tools around it, and `terminal.py` runs one command at a time in the workspace with a timeout, merged output, a character cap, an environment stripped of sensitive variables (`scrub_env`), and a hard blocklist for destructive commands. All are `ask` by default.

## Web server and API

`web/server.py` is a threaded stdlib HTTP server. It serves the static UI from disk (no template engine, no bundler; the session token is injected into a `<meta>` tag) and a JSON API:

- `GET /api/health`, `/api/status`, `/api/tools`, `/api/permissions`, `/api/secrets`, `/api/plugins`, `/api/mcp`, `/api/speech/status`
- `GET/PUT /api/settings`, `GET /api/models`, `POST /api/models/select`, `/api/models/unload`
- `GET/POST /api/conversations`, `GET/PATCH/DELETE /api/conversations/<id>`, `POST /api/chat`
- `GET /api/tasks`, `POST /api/tasks/<id>/approve|deny|cancel`, `GET /api/executions`
- `GET/POST /api/reminders`, `POST /api/reminders/<id>/complete`, `DELETE /api/reminders/<id>`
- `GET/DELETE /api/documents`, `POST /api/documents/index|search`, `DELETE /api/documents/<id>`
- `PUT/DELETE /api/secrets/<NAME>`
- `POST /api/plugins/<name>/load|unload`, `POST /api/mcp/reload`
- `POST /api/speech/transcribe`, `POST /api/speech/tts`
- `GET /api/events` — server-sent events from the event bus (`message.created`, `task.updated`, `reminder.due`, `model.changed`, `settings.updated`, `plugins.updated`, `mcp.updated`, `secrets.updated`)

Security model:

- **Bind**: `127.0.0.1` by default. A non-loopback `host` is refused unless `server.allow_remote` is true *and* a fixed token is configured (`server.token` or `IBI_API_TOKEN`).
- **Auth**: every `/api/*` request must present the session token in `X-IBI-Token` (or `?token=` for SSE, because EventSource cannot set headers). Comparison uses `hmac.compare_digest`. Without a fixed token, a random `secrets.token_urlsafe(24)` is generated per start.
- **DNS rebinding**: when not remote, the `Host` header must be a loopback name.
- **CORS**: `Access-Control-Allow-Origin` is echoed only for the local UI origins and `chrome-extension://` origins; other origins get no CORS headers.
- **Request limits**: JSON bodies require `Content-Type: application/json` and are capped at 1 MB; audio uploads at 25 MB. Unknown methods/paths return JSON errors.
- **Headers**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, and a Content-Security-Policy on the UI page.
- **Streaming**: `POST /api/chat` returns the reply; when the client asks for streaming, tokens are sent as SSE events as the provider yields them.

The SSE endpoint never carries secrets; `GET /api/secrets` returns variable *names* only.

## Chrome extension

`extension/` is a Manifest V3 extension with four parts: a popup (chat, "Page" context toggle, microphone, speak toggle, approval cards), a service worker (calls the IBI API, context menus), a content script (selected text and page text extraction, capped) and an options page (server URL limited to localhost, token, test connection). It only has host permissions for `http://127.0.0.1/*` and `http://localhost/*` and stores the token in `chrome.storage.local`.

## MCP and plugins

`ibi/mcp/server.py` implements MCP over newline-delimited JSON-RPC 2.0 on stdio (`initialize`, `tools/list`, `tools/call`, `ping`), negotiating protocol versions `2025-06-18`, `2025-03-26` or `2024-11-05`. It exposes the same tool registry as the agent; `ask` tools are refused because there is no interactive approver in that channel.

`ibi/mcp/client.py` + `manager.py` launch configured stdio servers (from `config.mcp_servers`), scrub the environment, resolve `${SECRET}` references from the secret store, list their tools and register them as `mcp_<server>_<tool>` in category `mcp` (`ask`). `POST /api/mcp/reload` restarts them.

Plugins are folders with a `plugin.json` manifest and a Python module exporting `setup(ctx)`. `PluginManager` validates the manifest and name, imports the module only when the plugin is in `plugins.enabled` (via settings, `ibi plugins load` or the API), and the plugin registers tools through `ctx.register_tool(...)` in category `plugins` (`ask`). Unloading removes its tools from the registry.

## Error handling and logging

- Expected failures (missing optional extra, Ollama down, missing model, permission denied, path outside workspace, tool validation error) are turned into short, actionable messages that name the fix. Tracebacks are not shown to the user.
- Tool handlers run inside `registry.execute`, which validates arguments against the JSON schema subset before calling, catches exceptions and returns a failed `ToolResult` with the error text.
- Logs go to `<IBI_HOME>/logs/ibi.log` (rotating) and, with `--verbose`, to the console. A filter redacts bearer tokens, API keys and the session token.
- Cancellation: task cancellation is cooperative (`ToolContext.check_cancel()`), HTTP handlers check for client disconnect where it matters, and the SSE stream closes on disconnect.

## Testing strategy

- `pytest` with fixtures in `tests/conftest.py`; each test uses a temporary `IBI_HOME` so real user data is never touched.
- Provider tests run against a local fake HTTP server that speaks the Ollama and OpenAI-compatible wire formats, including tool calls, streaming and error codes.
- Agent/task tests drive the real `Agent`, `TaskQueue`, registry and permissions with a fake provider.
- Web tests start the real server on an ephemeral loopback port and exercise auth, CORS, body limits, routes and SSE.
- Speech tests synthesize WAV files in memory and use fake streams; live tests that need a real microphone or model are skipped when unavailable.
- Integration tests (`test_integration.py`) include a real Tk widget run and live model/speech checks that skip when their dependency is absent.
- CI runs linting (ruff), security scanning (bandit), dependency audit (pip-audit), JS syntax checks (`node --check`) and the test suite on Ubuntu and Windows with Python 3.10 and 3.12.

## Design decisions and trade-offs

| Decision | Why | Trade-off |
| --- | --- | --- |
| Stdlib-only core, extras for speech/browser/docs | A 16 GB dual-core machine should not install PyTorch or a GUI toolkit stack to run a chat box; install size is measured in megabytes, not gigabytes | Optional features need an extra install step, which `ibi doctor` explains |
| Web UI instead of a Qt/PyQt desktop app | No binary wheel dependency, no build step, works from any browser, easy to test with Playwright, and is shared by the widget/extension | Needs a browser tab open for the full UI; the Tk widget covers the always-visible case |
| SQLite for everything | One file, WAL concurrency, FTS5 built in, no server | Not designed for multiple processes writing at once |
| Deterministic router before the LLM | Simple intents should not pay 2–15 s of CPU inference | Router patterns are deliberately narrow; unmatched requests fall through to the model |
| Approval queue instead of blocking prompts | Works the same from the web UI, widget, CLI and (by refusal) MCP; every side effect is recorded | An `ask` tool takes two steps (request, approve) |
| No embedding model by default | Avoids loading a second model on 16 GB machines and keeps indexing fast on CPU | Pure FTS5 search is keyword-based; hybrid search is opt-in |
| Only one loaded chat model | Ollama otherwise keeps several models resident, which exhausts RAM | Switching models pays a reload cost |
| No third-party web framework | Removes supply-chain and upgrade surface | The HTTP server and UI code are ours to maintain and test |
