# IBI — Intelligent Personal Assistant

**A local-first, modular AI assistant for modest hardware.** Chat, voice, local document search, browser and desktop tools, and MCP/plugin extensibility — with your conversations and files staying on your machine.

[![CI](https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI/actions/workflows/ci.yml/badge.svg)](https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)

![IBI chat in light mode](docs/screenshots/chat-light.png)

IBI is an independent rewrite of the MIT-licensed [S.A.R.A](UPSTREAM.md) assistant, rebuilt from scratch around a pluggable core that runs on a 5th-generation Intel Core i7 with 16 GB RAM and no dedicated GPU. The core is pure Python standard library; speech, browser automation and PDF reading are optional extras that are imported only when used.

> **Project status:** 0.1.x — first public release series (current: 0.1.1), solo-maintained. Everything in the "Verified" list below was exercised on real hardware; everything not verified is listed under [Known limitations](#known-limitations). Nothing here is claimed to work unless it was tested.

## Features

| Feature | What it does |
| --- | --- |
| **Chat with history** | Persistent conversations (SQLite) with streaming replies in the web UI, `ibi chat` in the terminal, and a Tkinter desktop widget. |
| **Local models (Ollama)** | Chat and tool calling against a local Ollama server. Only one model is loaded at a time: switching models unloads the previous one. |
| **Optional OpenAI-compatible providers** | Add any OpenAI-compatible endpoint (cloud or local) in settings. Off by default; the privacy guard refuses non-loopback providers until you turn it off. |
| **Model selection** | Pick a model in the UI (`Models` → Set) or with `ibi models use`. Lists installed Ollama models; shows what is loaded in memory and its size. |
| **Deterministic router** | A model-free fast path for simple things like "what time is it?" and reminder commands — answered in milliseconds without touching the LLM. |
| **Local document search / RAG** | Index folders of text, Markdown, code, HTML, DOCX and PDF files into SQLite FTS5 and search them, or let IBI add relevant passages as context to a question. Optional hybrid embeddings (off by default, because they load a second model). |
| **Offline speech recognition** | `faster-whisper` on CPU (`tiny.en` by default). Used from the web UI mic button, the extension, `ibi transcribe` and voice mode. |
| **Offline text-to-speech** | Windows SAPI, `piper` or `espeak-ng` (auto-detected). Used from the web UI speaker button, the extension, `ibi speak` and voice mode. |
| **Voice mode** | `ibi voice` listens for a wake word ("ibi", "hey ibi", …), transcribes the request offline, answers and speaks the reply. |
| **Browser automation** | Playwright (headless Chromium): open, read, extract links, click, type and submit, press keys, scroll, screenshot. |
| **Chrome companion extension** | "IBI Companion" MV3 extension: ask about the page you are on, send the selection or the page text, dictate with the microphone, approve tasks, hear replies. |
| **Desktop actions** | Open apps and websites, screenshots, volume, brightness, media keys and typing — each behind its own permission policy. |
| **Terminal** | Run a single shell command in the workspace after approval, with a timeout, scrubbed environment variables and a blocklist of destructive commands. |
| **Workspace files and coding help** | Read, list, search, write and edit files inside the workspace; `code_outline` summarises Python and other source files. |
| **Reminders** | Natural phrasing ("in 30 minutes", "tomorrow 9am") with a due notification in the UI and events. |
| **MCP server and client** | `ibi mcp serve` exposes IBI's tools over standard input/output (JSON-RPC 2.0); IBI can also connect to stdio MCP servers you configure. |
| **Plugins** | Drop a folder with `plugin.json` and `setup(ctx)` into `<IBI_HOME>/plugins` to register new tools. Plugins are imported only when you enable them. |
| **Web UI** | Vanilla HTML/CSS/JS with no build step: light and dark themes, chat, documents, reminders, activity/approvals, and a full settings view. |
| **Permissions and approvals** | Every tool belongs to a category with a policy of `allow`, `ask` or `deny`. "Ask" tools wait in a task queue until you approve or deny them, and every execution is recorded. |
| **Security basics** | Loopback-only web server with a per-session token, DNS-rebinding host check, strict CORS, API keys kept in a local `.env` store, redacted logs. |

## Quick start

**Requirements**

- Python 3.10 or newer (3.12 recommended)
- [Ollama](https://ollama.com/download) for local models (install it only from the official site)
- Git
- Optional: a microphone and speakers for voice features

**Windows (PowerShell)**

```powershell
git clone https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI.git
cd IBI

ollama pull qwen2.5:1.5b

powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1

.venv\Scripts\Activate.ps1
ibi doctor
ibi serve
```

**Linux (bash)**

```bash
git clone https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI.git
cd IBI

ollama pull qwen2.5:1.5b

bash scripts/install_linux.sh

source .venv/bin/activate
ibi doctor
ibi serve
```

The install scripts create `.venv`, install IBI with the `speech`, `browser` and `docs` extras, and download Playwright's Chromium. Both accept `--minimal` (`-Minimal` on Windows) to install the zero-dependency core only, and `--dry-run` (`-DryRun`) to print what they would do without running anything.

**Manual install**

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1      Linux: source .venv/bin/activate
pip install -e ".[speech,browser,docs]"    # or just: pip install -e .   (core only, no dependencies)
python -m playwright install chromium      # only for the browser_* tools
```

**First run**

`ibi serve` starts the local web UI on <http://127.0.0.1:8765> and opens your browser. The UI authenticates itself with a random token generated for the session, so there is nothing to log in to. If the browser does not open, copy the URL printed in the terminal. `ibi doctor` checks Python, Ollama, the selected model, speech, browser automation and optional extras and tells you what is missing.

IBI is not published to PyPI; install it from a clone.

## CLI at a glance

```text
ibi serve      [--host HOST] [--port PORT] [--no-browser]   start the web UI and API
ibi ask        "What files changed in my workspace?"        one question, answer printed
ibi chat       [--conversation ID] [--no-router] [--no-rag]  interactive terminal chat with inline approvals
ibi doctor     [--json]                                     check the environment and dependencies
ibi index      [--no-recursive] [paths...]                  index documents for local search
ibi search     "compost schedule" [-k 4]                    search indexed documents
ibi models     list | use NAME | unload                      list, select or unload models
ibi voice      [--no-wake] [--silent] [--once]              hands-free wake-word voice mode
ibi transcribe audio.wav [--language en] [--json]           offline speech-to-text
ibi speak      "Done." [-o reply.wav]                       offline text-to-speech
ibi widget     [--conversation ID]                          floating desktop widget (Tkinter)
ibi plugins    list | load NAME | unload NAME               manage plugins
ibi mcp        serve | list                                 MCP server over stdio, or configured servers
ibi version
```

Global options: `--home DIR` (override the data folder), `--verbose`, `--version`. Every subcommand has `--help`. `python -m ibi` works the same way.

## Screenshots

Screenshots of the running application are in [`docs/screenshots/`](docs/screenshots). They were captured from a live `ibi serve` instance on Windows 11.

| | |
| --- | --- |
| ![Chat, light theme](docs/screenshots/chat-light.png) | ![Chat, dark theme](docs/screenshots/chat-dark.png) |
| Chat, light theme | Chat, dark theme |
| ![Answer with document context](docs/screenshots/chat-rag.png) | ![Approval prompt](docs/screenshots/approval.png) |
| Answer grounded in indexed documents | A tool that needs approval |
| ![Documents](docs/screenshots/documents.png) | ![Activity and history](docs/screenshots/activity.png) |
| Local document search | Activity, approvals and execution history |
| ![Settings](docs/screenshots/settings.png) | ![Providers](docs/screenshots/settings-providers.png) |
| Settings: model, permissions, workspace limits | Providers and API keys |
| ![Extensions](docs/screenshots/settings-extensions.png) | ![Reminders](docs/screenshots/reminders.png) |
| MCP servers, plugins and the extension token | Reminders |

## Hardware and performance

IBI is built for a machine like: **Intel Core i7 (5th generation), 16 GB DDR3, integrated graphics, no dedicated GPU, Windows 11 or Linux Mint**. Design choices that follow from that target:

- **Small context, short replies.** Defaults are `num_ctx` 4096 and `num_predict` 384; `qwen2.5:1.5b` or `qwen2.5:0.5b` are the recommended models. `docs/hardware.md` explains the trade-offs.
- **One model in memory.** Selecting a model unloads the previous one. Embeddings for RAG are off by default because they load a second model; hybrid search is opt-in.
- **Lazy imports.** Playwright, faster-whisper, pypdf and Tkinter are imported only when the feature is first used; the core imports nothing outside the standard library.
- **A model-free router** answers simple intents in milliseconds, so trivial requests never wait for a 1.5B model.
- **A tiny tool surface per prompt.** At most 8 tool schemas are sent to the model per step (default), which keeps prompt evaluation fast on CPU.

Measured numbers on the development machine, with `qwen2.5:1.5b` on CPU:

| Measurement | Result |
| --- | --- |
| IBI idle process memory (CLI/agent) | 39 MB RSS |
| Deterministic router reply | 19 ms median |
| LLM reply, warm (prompt cached) | 2.3 s median (~11.5 tokens/s) |
| LLM reply, cold (model load + first prompt) | 15.0 s |
| LLM reply, warm process but uncached prompt | 11.8 s first, then ~1.5 s |
| Memory used by Ollama while the model is loaded | ~1.1 GB (CPU, 0 MB VRAM) |
| Indexing 40 Markdown files (124 KB) into 160 chunks | 0.49 s |
| Document search | 1.7 ms median |
| Offline TTS (Windows SAPI) / STT (`tiny.en`) | 1.7 s / 4.9 s cold, 1.1 s warm |

> **These numbers were measured on a 13th-generation Intel Core i7-1355U, not on the target 5th-generation machine**, which was not available. Expect slower LLM and speech figures on the target hardware; router, search and memory numbers should be close, because they are dominated by Python and SQLite rather than the CPU. Run `python benchmarks/perf_probe.py --speech` on your own machine for real numbers. Full results, methodology and caveats: [`benchmarks/RESULTS.md`](benchmarks/RESULTS.md) and [`docs/hardware.md`](docs/hardware.md).

## Security and privacy

- **Local by default.** IBI listens on `127.0.0.1` only and talks only to a loopback Ollama server. Non-loopback LLM providers are refused while `privacy.local_only` is true (the default).
- **Token-protected API.** Each `ibi serve` run generates a random token; requests must present it. Binding to a non-loopback address requires `server.allow_remote` and a fixed token. The browser extension only ever connects to `127.0.0.1`/`localhost`.
- **Permissions for side effects.** Terminal, browser, desktop, file writes, MCP and plugin tools default to `ask`: nothing runs until you approve it in the UI, the widget, `ibi chat`, or (for requests made over MCP) nothing runs at all. Destructive commands and paths are hard-denied regardless of policy.
- **Secrets stay out of the repo and out of settings.** API keys live in `<IBI_HOME>/.env` (or the process environment), never in `config.json`; the settings API returns only variable names. Logs redact token-like strings.
- **Error messages and recovery.** Interrupted tasks are recovered on startup with an explanation, requests can be cancelled, `ibi ask --json` and `doctor --json` are machine-readable, and failures name the missing dependency and the exact command to install it.

Details: [`docs/permissions.md`](docs/permissions.md) and [`SECURITY.md`](SECURITY.md). Please report vulnerabilities privately as described in `SECURITY.md` — and **do not run the ZIP file that the old upstream README linked to** (see [`UPSTREAM.md`](UPSTREAM.md#security-note-the-zip-file-linked-from-the-upstream-readme)).

## Configuration

Settings live in `<IBI_HOME>/config.json`:

- Windows: `%APPDATA%\IBI`
- Linux: `$XDG_CONFIG_HOME/ibi` or `~/.config/ibi`
- Override with `--home DIR` or `IBI_HOME`

The folder also holds `.env` (secrets), `ibi.db` (SQLite), `documents/`, `workspace/`, `plugins/`, `logs/`, `screenshots/` and `tmp/`. Every setting can be changed in the web UI (Settings) or in `config.json`; `IBI_MODEL`, `IBI_NUM_CTX`, `IBI_NUM_PREDICT`, `IBI_HOME` and a few more can be set as environment variables. See [`docs/configuration.md`](docs/configuration.md) for every key, default and range, and [`.env.example`](.env.example) for the environment variables.

## Project documentation

| Document | Contents |
| --- | --- |
| [`docs/installation.md`](docs/installation.md) | Detailed installation, optional extras, troubleshooting |
| [`docs/configuration.md`](docs/configuration.md) | Every setting, environment variable, file locations |
| [`docs/permissions.md`](docs/permissions.md) | Permission categories, overrides, approvals, hard denials |
| [`docs/hardware.md`](docs/hardware.md) | Target machine, model choices, tuning, measuring your own hardware |
| [`docs/plugins.md`](docs/plugins.md) | Writing a plugin, the `PluginContext` API, example |
| [`docs/mcp.md`](docs/mcp.md) | Using IBI as an MCP server, configuring MCP servers |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | How the pieces fit together, data flow, design decisions |
| [`CHANGELOG.md`](CHANGELOG.md) | Release history |
| [`ROADMAP.md`](ROADMAP.md) | What is planned next, and what is explicitly not planned |
| [`UPSTREAM.md`](UPSTREAM.md) | Lineage from S.A.R.A, what was kept and replaced, verification commands |
| [`docs/codex-for-open-source.md`](docs/codex-for-open-source.md) | Maintainer statement: upstream, contributions, responsibilities, roadmap |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Development setup, tests, style, commit and PR expectations |
| [`SECURITY.md`](SECURITY.md) | Threat model, reporting a vulnerability, known upstream risk |
| [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) | Contributor Covenant 2.1 |
| [`benchmarks/RESULTS.md`](benchmarks/RESULTS.md) | Raw performance and memory measurements |

## Verified and not verified

**Verified by running it** (Windows 11 development machine unless noted):

- Automated tests: unit and integration tests covering config, storage, router, agent loop, tools, permissions, RAG, speech wrappers, MCP, plugins, CLI, web API, security rules and the Tk widget; a real-Tk integration test drives the widget through chat, an LLM turn and an approval. See [CONTRIBUTING.md](CONTRIBUTING.md) for the commands and the CI badge for the latest Windows/Linux runs.
- Live Ollama with `qwen2.5:1.5b`: chat, streaming, tool calling, deterministic router, model listing/switching/unloading.
- Live Playwright Chromium against a local test page: `browser_open`, `browser_read`, `browser_links`, `browser_type` (with submit), `browser_press`, `browser_scroll`, `browser_screenshot`.
- Live services: `web_search`, `web_fetch`, `weather_get`, `system_info`, `desktop_screenshot`, `terminal_run`, `files_*`, `code_outline`, `reminders_*`, `docs_index`/`docs_search`.
- Offline audio: Windows SAPI speech synthesis, then `faster-whisper` transcription of that audio (transcript matched the source sentence exactly).
- The web UI was driven in a real browser to produce every screenshot in `docs/screenshots/`.
- The example `notes` plugin through the plugin manager and test suite.

**Not verified** — see [Known limitations](#known-limitations).

## Known limitations

- **Target hardware was not measured.** The benchmark machine is a 13th-generation Core i7-1355U; the intended 5th-generation i7 / DDR3 machine was not available. The benchmark script is included so the numbers can be reproduced there.
- **Linux desktop actions were not exercised on a real Linux desktop.** The Linux code paths (`xdotool`, `amixer`/`pactl`, `brightnessctl`, `playerctl`, `gnome-screenshot`/`scrot`/`grim`, `espeak-ng` TTS) are unit-tested and the test suite runs on Ubuntu in CI, but I have not clicked through them on Linux Mint. Windows is the platform verified interactively.
- **Piper TTS was not exercised on real audio** (it needs a downloadable voice model); Windows SAPI was. `espeak-ng` output quality was not evaluated.
- **Desktop volume, brightness, media keys, app launching and synthetic typing** are unit-tested with fakes; only `desktop_screenshot` was exercised live. These touch real system state, so test them on your machine before relying on them.
- **The Chrome extension was not loaded in a real Chrome profile.** Its manifest is valid MV3, its JS passes `node --check`, and the server endpoints it calls (chat, tasks, speech, token auth, CORS for `chrome-extension://` origins) are covered by tests — but the popup/options flow itself is untested in a browser.
- **A real microphone was not used.** The voice loop, wake-word detection, capture loop and tool wiring are unit-tested with fake audio streams, and `speech/wake.py` targets `sounddevice`; actual capture depends on your audio device and was not exercised here.
- **Cloud OpenAI-compatible providers were tested against a local fake server**, not against a real vendor API (no keys were used). Local OpenAI-compatible servers such as llama.cpp were not exercised either.
- **Hybrid embeddings for RAG were not measured** (`nomic-embed-text` was not pulled); the code path is unit-tested.
- **MCP** is tested against scripted stdio servers and in-process JSON-RPC tests, not against third-party MCP servers.
- **Scale limits:** single user, single machine; no HTTPS (localhost only); no multi-user accounts; no mobile app; no PyPI package or standalone installer yet (install from a clone).
- **Windows 10 and macOS** are not tested; macOS desktop actions are not implemented.

## Roadmap

Short version: 0.1.x is a stabilisation series (fixes from real use on the target hardware, Linux desktop verification, extension walkthrough, packaging). See [`ROADMAP.md`](ROADMAP.md) for what is planned, what is under consideration, and what is explicitly out of scope.

## Contributing

Contributions are welcome — bug reports, documentation fixes and focused pull requests alike. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) first. Reports of untested features or claims in the docs are treated as bugs.

## License and attribution

MIT. See [`LICENSE`](LICENSE).

IBI started from the MIT-licensed **S.A.R.A — Smart Autonomous Response Assistant** by Omkar Pednekar. The original git history (`4ce2594`, `15e3f53`), copyright notice and attribution are preserved: `4ce2594` is the exact upstream root commit, and upstream's final README edit (`6a0a77f`) is carried as `15e3f53` with the ZIP file it links to left out. The S.A.R.A code itself has been replaced by a new implementation. [`NOTICE`](NOTICE) and [`UPSTREAM.md`](UPSTREAM.md) record exactly what was kept, what was replaced and how to verify it from the git history.

## Maintainer

**Muhammad Ibraheem Tahir** — creator and (currently sole) maintainer of IBI. This is a personal open-source project with no company backing, no funding and no other contributors yet. See [`docs/codex-for-open-source.md`](docs/codex-for-open-source.md) for the maintainer statement.
