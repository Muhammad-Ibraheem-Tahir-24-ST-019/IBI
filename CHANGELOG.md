# Changelog

All notable changes to IBI are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [semantic versioning](https://semver.org/); pre-1.0 minor releases may change internals and the database schema.

## [Unreleased]

### Documentation

- Corrected the upstream lineage in `UPSTREAM.md`, `NOTICE`, `README.md`, `SECURITY.md` and `docs/codex-for-open-source.md`. The upstream repository's history is `4ce2594 → 7f7aaee → 4c92f72 → 6a0a77f`; `15e3f53` in this repository is a re-authored copy of upstream `6a0a77f` without the ZIP file (same author, dates, message, README change and every other file), so its hash differs from upstream's and `7f7aaee`, `4c92f72`, `6a0a77f` do not appear in IBI's history. No code, behaviour or release content changed.

## [0.1.1] - 2026-12-26

Patch release with one race fix.

### Fixed

- A task's conversation message is now written before the task is marked `done` or `failed`. Previously, a caller that waited for a task to finish (terminal chat after approval, API polling, tests) could see the task complete a moment before its result message appeared in the thread. Exposed by an intermittent `IndexError` in `tests/test_agent_tasks.py` on a busy Windows CI runner; covered by a new regression test. The suite is now 271 tests (269 passed, 2 skipped on Windows with all extras).

## [0.1.0] - 2026-12-26

First public release. IBI 0.1.0 is a complete rewrite of the MIT-licensed S.A.R.A assistant (see [`UPSTREAM.md`](UPSTREAM.md)) for modest hardware: a Python standard-library core with optional extras, a local web UI, permissioned tools, and Windows/Linux install scripts.

### Added

- **Core**
  - `ibi` package with a `Services` container wiring configuration, SQLite storage, providers, tools, permissions, RAG, speech, MCP, plugins, the agent, the task queue and the browser session.
  - Configuration with defaults, typed partial updates, validation, environment overrides and a cross-platform `IBI_HOME` (`%APPDATA%\IBI`, `~/.config/ibi`).
  - `SecretStore` keeping API keys in `<IBI_HOME>/.env`; never in `config.json` and never returned by the API.
  - SQLite (WAL) storage for conversations, messages, tasks, executions, reminders, documents, chunks, embeddings and FTS5.
  - Agent loop with a deterministic router, bounded history, RAG context injection, keyword-based tool selection (at most 8 schemas per step), multi-step tool calling and a streaming path.
  - Provider registry: local Ollama (native `/api/chat`, model listing, `/api/ps` loaded-model info, unload, embeddings) and optional OpenAI-compatible providers; a single-loaded-chat-model policy when switching models; privacy guard refusing non-loopback providers by default.
  - Permission manager with `allow` / `ask` / `deny` policies for 11 categories and per-tool overrides; hard limits that no policy can override.
  - Task queue with a single worker thread, approvals, denial, cooperative cancellation, execution history and recovery of interrupted tasks at startup.
  - Redacting log setup and environment scrubbing for child processes.
- **Tools (32 built-in)**
  - Browser (Playwright/Chromium): `browser_open`, `browser_read`, `browser_links`, `browser_click`, `browser_type`, `browser_press`, `browser_scroll`, `browser_screenshot`.
  - Desktop: `desktop_open_app`, `desktop_screenshot`, `desktop_volume`, `desktop_brightness`, `desktop_media`, `desktop_type_text`, `web_open`.
  - Workspace files and coding help: `files_list`, `files_read`, `files_search`, `files_write`, `files_edit`, `code_outline`.
  - Terminal: `terminal_run` with timeout, output cap, scrubbed environment and a blocklist of destructive commands.
  - Documents: `docs_index`, `docs_search` over text, Markdown, code, HTML, DOCX and PDF (PDF needs the `docs` extra), with SQLite FTS5 BM25 search and optional hybrid embeddings (off by default).
  - Web: `web_search`, `web_fetch` (SSRF-guarded), `weather_get`.
  - Reminders: `reminders_add`, `reminders_list`, `reminders_complete` with natural-language due parsing and a due-notification scheduler.
  - System: `time_now`, `system_info`.
- **Speech**
  - Offline STT via `faster-whisper` (lazy-loaded, CPU `int8`, default `tiny.en`).
  - Offline TTS via Windows SAPI, Piper or `espeak-ng` (auto-detected).
  - Voice mode: `ibi voice` with wake words (`ibi`, `hey ibi`, `hi ibi`, `ok ibi`), RMS-based voice activity detection, conversation continuity and spoken replies.
  - `ibi transcribe` and `ibi speak` commands; microphone and speaker controls in the web UI.
- **Interfaces**
  - Local web UI (vanilla HTML/CSS/JS, no build step): light and dark themes, chat with streaming and approval cards, conversation history, documents, reminders, activity/approvals and execution history, settings (model, features and privacy, permissions matrix and per-tool overrides, providers and API keys, voice, workspace limits, MCP servers, plugins, extension URL and token).
  - Threaded HTTP server with a JSON API, server-sent events, per-session API token, DNS-rebinding host check, CORS restricted to the local UI and `chrome-extension://` origins, JSON/audio body limits, security headers and a Content-Security-Policy on the UI page.
  - CLI: `serve`, `ask`, `chat`, `doctor`, `index`, `search`, `models`, `voice`, `transcribe`, `speak`, `widget`, `plugins`, `mcp`, `version`; `ask` and `doctor` support `--json`.
  - Tkinter floating widget (`ibi widget`) with inline approvals.
  - Chrome Manifest V3 companion extension ("IBI Companion"): page and selection context, microphone input, spoken replies, approval cards, context menu and an options page restricted to localhost.
- **Extensibility**
  - MCP server (`ibi mcp serve`, JSON-RPC 2.0 over stdio) exposing IBI's built-in tools; tools with policy `ask` are refused over MCP.
  - MCP client for configured stdio servers, registering their tools as `mcp_<server>_<tool>` in the `mcp` category, with scrubbed environments and `${SECRET}` resolution.
  - Plugin system: folder with `plugin.json` and `setup(ctx)`; `PluginContext.register_tool()`; plugins are imported only when enabled; example `notes` plugin.
- **Quality and documentation**
  - 270 automated tests (268 passed, 2 platform-specific skips on Windows) including a fake Ollama/OpenAI-compatible server, fake audio, a real Tk widget test and real-server web API/security tests.
  - GitHub Actions CI (ruff, bandit, pip-audit, JS syntax check, pytest on Ubuntu and Windows with Python 3.10 and 3.12), Dependabot, issue templates and PR template.
  - Install scripts for Windows (`scripts/install_windows.ps1`) and Linux (`scripts/install_linux.sh`) with minimal and dry-run modes.
  - Benchmark probe (`benchmarks/perf_probe.py`) and published results with the measurement machine and its limitations clearly stated (`benchmarks/RESULTS.md`).
  - Documentation: README, `ARCHITECTURE.md`, `UPSTREAM.md`, `NOTICE`, `ROADMAP.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `.env.example`, `docs/installation.md`, `docs/configuration.md`, `docs/permissions.md`, `docs/plugins.md`, `docs/mcp.md`, `docs/hardware.md`, `docs/codex-for-open-source.md`.
  - Ten screenshots captured from the running web UI (`docs/screenshots/`).
  - Original IBI logo and icon set.

### Changed

- Replaced the S.A.R.A name, branding, PyQt5 HUD and JARVIS-style persona prompt with IBI, a local web UI / CLI / widget / extension, and a neutral assistant persona.
- Replaced `openai-whisper` (PyTorch) with `faster-whisper` and `pyttsx3` with SAPI / Piper / `espeak-ng`.
- Replaced direct PyAutoGUI automation with permissioned tools, an approval queue and an execution history.
- Replaced the OpenClaw gateway client with an opt-in OpenAI-compatible provider type.
- Replaced the upstream README with this project's documentation. Upstream attribution is preserved in `LICENSE`, `NOTICE` and `UPSTREAM.md`.

### Removed

- Legacy S.A.R.A files (`sara.py`, `build.py`, `test_llm.py`, `setup.bat`, `sara_config.json`, `requirements.txt`, `assets/banner.png`) from the working tree. They remain available in git history at `15e3f53` (this repository's copy of upstream `6a0a77f` without the ZIP).

### Security

- Loopback-only web server by default; non-loopback binding requires `server.allow_remote` and a fixed token; API token compared in constant time; `Host` header validation; strict CORS; body size limits; CSP on the UI.
- Secrets never stored in `config.json`, never returned by the API, redacted from logs; provider keys and MCP `env` references resolved from `.env`.
- SSRF guard on `web_fetch`, scheme allowlists on web and browser tools, workspace confinement for file tools, terminal blocklist and scrubbed environment, hard-deny validators that fail closed.
- Documented a suspicious ZIP file linked from the upstream README (`UPSTREAM.md`, `SECURITY.md`); it was never downloaded, extracted or executed and is not part of this repository or its history.

### Known limitations at 0.1.0

- Benchmarks were measured on a 13th-generation Intel Core i7-1355U, not on the target 5th-generation hardware.
- Linux desktop actions, Piper/`espeak-ng` audio output, interactive desktop volume/brightness/media/typing, the Chrome extension inside a real Chrome profile, real microphone capture, cloud provider APIs, hybrid embeddings and third-party MCP servers were not exercised end to end. See the README's "Known limitations" section for the full list.
- Not published to PyPI; no standalone installer; single-user local use only; no database migration system yet.

[Unreleased]: https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI/releases/tag/v0.1.1
[0.1.0]: https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI/releases/tag/v0.1.0
