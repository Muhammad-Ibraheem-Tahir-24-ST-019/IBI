# Maintainer statement (Codex for Open Source application)

This page is the factual record of what IBI is, where it comes from, what I built, what I commit to maintain, and what the project's next steps are. It is written to be used as the basis for the Codex for Open Source application and for anyone evaluating the project. Every claim here can be checked against the repository, its git history or the files it names.

## At a glance

| | |
| --- | --- |
| Project | **IBI — Intelligent Personal Assistant** |
| Repository | <https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI> (public, MIT) |
| First release | 0.1.0, 2026-12-26 |
| Current patch | 0.1.1, 2026-12-26 |
| Maintainer | Muhammad Ibraheem Tahir (solo) |
| Language | Python 3.10+ (core: standard library only), vanilla JavaScript/CSS, PowerShell, bash |
| What it is | A local-first, permission-gated, modular AI assistant for modest hardware: chat with local models via Ollama, offline speech recognition and synthesis, local document search, browser/desktop/terminal automation, MCP, plugins, a local web UI, a Tk widget and a Chrome companion extension |
| Origin | An independent rewrite of the MIT-licensed **S.A.R.A — Smart Autonomous Response Assistant** by Omkar Pednekar, started from a fork of it |
| Licence | MIT (upstream copyright line retained alongside the new one) |

## 1. The upstream project

- **Name and lineage:** S.A.R.A — "Smart Autonomous Response Assistant", also described in its own README as "JARVIS-class voice-controlled AI desktop assistant".
- **Original author:** Omkar Pednekar (`pednekaro365@gmail.com`), original commit `4ce2594` dated 2026-05-08 on the `Omkar-ai-25/Sara-the-ai-assistant` project.
- **Licence:** MIT. The original `LICENSE` is retained (old and new copyright lines) and the full text is unchanged in substance; see `LICENSE` and `NOTICE`.
- **Path to this repository:** `4ce2594` (Omkar Pednekar) → `Orianagroovy128/Sara-the-ai-assistant`: `7f7aaee` (a merge commit whose tree is identical to `4ce2594`), `4c92f72` (adds only `assets/assistant_Sara_ai_the_v2.4.zip`), `6a0a77f` "Update README.md" (points four README links at that ZIP; head of the upstream repository) → `Muhammad-Ibraheem-Tahir-24-ST-019/Sara-the-ai-assistant` (a GitHub fork of it with no commits of its own, so the same history and head `6a0a77f`; not modified) → this project. IBI's first commit is `4ce2594` unchanged (same hash). Its second commit, `15e3f53`, is a re-authored copy of `6a0a77f` — same author, dates, message, README change and every other file — with the ZIP left out. Because the tree differs, the hash differs: `15e3f53` is a new commit object that does not exist in either Sara repository on GitHub (the API returns 422 "No commit found"), and upstream's own hashes `7f7aaee`, `4c92f72`, `6a0a77f` are not in IBI's history. The two intermediate commits were omitted for exactly that reason: one changed nothing and the other only added the ZIP.
- **What the upstream was technically:** a single-file PyQt5 "holographic HUD" assistant (`sara.py`, ~1,300 lines, plus `build.py`) with `torch`, `openai-whisper`, `pyaudio`, `pyttsx3`, `pycaw`, `PyAutoGUI` and `requests` dependencies; a hard-coded "witty, sarcastic" JARVIS persona; wake word "sara"; Ollama plus a local "OpenClaw" gateway client on `127.0.0.1:18789`; PyAutoGUI automation with no permission layer; a SQLite reminder table; no tests beyond `test_llm.py` (a connectivity check); and four README links that the second upstream owner pointed at a ZIP file committed in the upstream repository (`6a0a77f`).
- **What was kept:** the MIT licence and copyright, the upstream git history as described above (the original root commit unchanged, upstream's README edit carried without the ZIP), the product idea and feature scope (wake-word voice assistant, offline Whisper, local LLM, desktop control, reminders, weather, web search), and the local-first goal.
- **What was not kept:** all upstream application code. The legacy files (`sara.py`, `build.py`, `test_llm.py`, `setup.bat`, `sara_config.json`, `requirements.txt`, `assets/banner.png`) are removed from the working tree in a dedicated commit (`95fd0d5`) and remain readable at `15e3f53` in history. No code from them is imported, executed or redistributed in IBI. The S.A.R.A persona prompt and the OpenClaw gateway client were removed. The original Sara repository was not modified.
- **Security issue found upstream:** the ZIP linked from the upstream README (`assets/assistant_Sara_ai_the_v2.4.zip`, about 467 KB) matches the pattern of a supply-chain lure. **It was never downloaded, extracted or executed as part of this work**, and it is not in IBI or its history. `UPSTREAM.md` and `SECURITY.md` warn about it in detail. The legacy code itself does not download or run the ZIP.

Full detail and verification commands: [`../UPSTREAM.md`](../UPSTREAM.md) and [`../NOTICE`](../NOTICE).

## 2. My actual contributions

I am the sole author of everything in IBI that is not upstream history. Specifically:

- **Design and implementation of the entire `ibi` package** (~10,500 lines of Python, standard library only in the core): configuration with validation and environment overrides; SQLite storage (WAL, FTS5) for conversations, messages, tasks, executions, reminders, documents, chunks and embeddings; a provider layer for Ollama and OpenAI-compatible endpoints with a single-loaded-model policy; the agent loop with a deterministic router, bounded history, RAG context, keyword-based tool selection and multi-step tool calling; the permission manager and task queue with approvals, denial, cancellation, startup recovery and execution history; the secret store (`.env`) and redacting log setup; the RAG indexer (text, Markdown, code, HTML, DOCX, PDF), chunker and BM25 search with optional hybrid embeddings; the speech layer (`faster-whisper` STT, SAPI/Piper/espeak-ng TTS, the RMS-VAD capture loop, wake-word detection and voice loop); the MCP server and stdio client; the plugin loader and API; the Playwright wrapper; cross-platform desktop operations; the Tkinter widget; the argparse CLI (14 subcommands); and the threaded HTTP server with token auth, host checks, CORS rules, body limits, security headers, SSE events and the REST API.
- **All 32 built-in tools and their permission policies and hard limits** (workspace confinement, terminal blocklist and environment scrubbing, SSRF guard, URL scheme checks, size caps).
- **The local web UI** (~4,000 lines of hand-written HTML/CSS/JS with no framework and no build step): light and dark themes, chat with streaming and approval cards, conversation history, documents, reminders, activity/execution history, and the settings view (model, permissions matrix and per-tool overrides, providers and API keys, voice, workspace limits, MCP, plugins, extension token).
- **The Chrome MV3 companion extension** ("IBI Companion"): popup chat with page/selection context, microphone dictation, spoken replies, approval cards, context menu and options page.
- **The IBI logo and icon set**: a small original SVG mark (`ibi/web/static/assets/logo.svg`) and the PNG icons generated from it for the web UI (`ibi/web/static/assets/`), the Chrome extension (`extension/icons/`) and the widget. No third-party artwork was copied; the README badges are plain shields.io links.
- **The automated test suite** (~5,500 lines, 271 tests: 269 passed and 2 platform-specific skips on Windows): unit and integration tests for every module, a fake Ollama/OpenAI-compatible HTTP server, a real Tk widget test, real-server web API tests, security-rule tests, MCP JSON-RPC tests and speech tests with synthetic audio.
- **The benchmark probe and published results** (`benchmarks/perf_probe.py`, `benchmarks/RESULTS.md`, `benchmarks/results-2026-12-26.json`), measured on my development machine with a clear note that it is not the target hardware.
- **Install scripts for Windows and Linux** (`scripts/install_windows.ps1`, `scripts/install_linux.sh`), **CI** (`.github/workflows/ci.yml`, Dependabot config), issue templates and PR template.
- **Documentation**: `README.md`, `ARCHITECTURE.md`, `UPSTREAM.md`, `NOTICE`, `CHANGELOG.md`, `ROADMAP.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `.env.example`, `docs/installation.md`, `docs/configuration.md`, `docs/permissions.md`, `docs/plugins.md`, `docs/mcp.md`, `docs/hardware.md` and this page; plus the ten screenshots in `docs/screenshots/` captured from the running web UI.
- **The example plugin** (`examples/plugins/notes`).

I did **not** write the original S.A.R.A code, and I do not present IBI as entirely original. The first two commits in the history carry upstream content and authors: `4ce2594` is the original S.A.R.A v5 commit by Omkar Pednekar, and `15e3f53` carries Orianagroovy128's README edit (re-committed here without the ZIP). This project has **no other contributors** at the time of writing, no stars, forks, downloads or users that I can claim, and no funding. I will not add numbers like these to the project unless they are real and verifiable.

## 3. Improvements over the upstream

| Area | S.A.R.A v5 (legacy files at `15e3f53`) | IBI 0.1.x |
| --- | --- | --- |
| Install footprint | PyQt5, PyTorch, openai-whisper, PyAudio, PyAutoGUI, psutil, pycaw and more (multi-GB) | Core installs **zero** third-party packages; speech, browser and PDF are optional extras with lazy imports |
| Memory / CPU target | Desktop GPU-class assumptions | Tuned for a 5th-gen i7 / 16 GB / no dGPU: 39 MB idle process memory, 2–4k context, short replies, one model loaded at a time, deterministic fast path |
| Speech | openai-whisper (PyTorch) + pyttsx3 | faster-whisper `tiny.en` CPU `int8`; SAPI / Piper / espeak-ng TTS; a real wake-word voice mode with unit-tested capture loop |
| Interfaces | One PyQt5 HUD window | Local web UI (light/dark, responsive, no build step), terminal `ibi chat`/`ibi ask`, Tkinter floating widget, Chrome MV3 companion extension, REST + SSE API |
| Model backends | Ollama + local OpenClaw gateway client | Ollama native API and generic OpenAI-compatible providers; keys only in `.env`; privacy guard refusing non-loopback providers by default |
| Automation safety | PyAutoGUI and shell calls with no gate | 32 tools in 11 categories; `allow`/`ask`/`deny` policies with per-tool overrides; approval queue; execution history; cancellation; workspace confinement; terminal blocklist, timeout and environment scrubbing; SSRF and URL-scheme checks |
| Extensibility | None | MCP server (`ibi mcp serve`) and MCP client; plugin API with manifests and explicit enabling |
| Documents | None | Local indexing (text, Markdown, code, HTML, DOCX, PDF) into SQLite FTS5 with RAG context and optional hybrid embeddings |
| Persistence | Ad-hoc reminders table | SQLite for conversations, messages, tasks, executions, reminders and the document index |
| Tests and quality gates | `test_llm.py` connectivity probe | 271 pytest tests (unit + integration; 269 pass, 2 skipped on Windows), ruff, bandit, pip-audit, JS syntax check, CI on Ubuntu and Windows with Python 3.10 and 3.12 |
| Documentation | README with redirected download links | README, architecture, configuration, permissions, plugins, MCP, hardware guide, installation, security policy, contributing, code of conduct, changelog, roadmap, honest limitations, attribution records |
| Provenance | README links rewritten to a ZIP | Complete lineage table, retained upstream history and copyright, explicit list of what was kept and removed |

## 4. What is verified, and what is not

Verified by execution on Windows 11 (for details see `README.md` and `benchmarks/RESULTS.md`): the automated tests; live Ollama chat, tool calling, routing and model switching with `qwen2.5:1.5b`; live Playwright browser tools against a local page; live web search, web fetch, weather, system info, screenshot, terminal, file, reminder and document tools; a real SAPI → faster-whisper audio round trip with an exact transcript match; the web UI in a real browser (the screenshots); the Tk widget through a real-Tk test; the example plugin.

Not verified, and stated as such in the README: the target 5th-generation hardware (no machine available; benchmarks are from an i7-1355U); the Linux desktop actions on a real Linux desktop (unit-tested, CI on Ubuntu); Piper and espeak-ng audio output; desktop volume/brightness/media/typing interactively; the Chrome extension inside a real Chrome profile; a real microphone; cloud provider APIs; hybrid embeddings; third-party MCP servers.

## 5. Maintenance responsibilities

As the maintainer I am responsible for, and commit to:

- **Keeping the project honest.** The README's verified/limitations lists, benchmark notes and this statement are kept accurate after every release. If a feature is not tested on a platform, it is labelled that way.
- **Security.** Reviewing reports sent through GitHub's private vulnerability reporting (see `SECURITY.md`), fixing confirmed issues, and warning users about upstream risks such as the ZIP file. Provider keys stay out of the repository and out of settings; logs stay redacted; the web server stays loopback-first.
- **Issue triage.** Reading and labelling bug reports and feature requests, asking for the `ibi doctor --json` output and logs when needed, and closing reports that cannot be reproduced with an explanation. This is a solo, unpaid project: I aim to respond within about a week, but I do not promise a fixed SLA.
- **Reviews.** Every pull request is reviewed for tests, permission and security impact, honest claims, and attribution before merge. I do not merge code I cannot test or understand.
- **Releases.** Semantic versions, a `CHANGELOG.md` entry per release, a tagged GitHub release, and dependency updates from Dependabot. Pre-1.0, minor versions may change internals and the database schema; breaking changes are called out in the changelog.
- **Dependencies and supply chain.** The core has no third-party dependencies. Extras are minimal, pinned by lower bounds in `pyproject.toml`, checked by `pip-audit` in CI, and updated deliberately. I will not add a dependency that is not needed for a tested feature.
- **Documentation.** Every user-visible change comes with documentation; the architecture document is updated when module boundaries or data flows change.
- **Bus factor.** This is currently a one-person project, which is its main structural risk. Everything needed to continue is in the repository: architecture, tests, install scripts, benchmarks, attribution records and CI. If I step away, the MIT licence lets anyone continue under the same terms, keeping the attribution notices.

If selected for Codex for Open Source, I would use it where the project is weakest right now: closing the gaps listed as "not verified" (walking through the extension in Chrome, real-microphone voice mode, Linux Mint desktop actions), expanding tests for the least-covered tools, triaging and fixing community issues faster, and preparing packaging (a PyPI release and a simple launcher) for 0.2. No funding, time or compute has been received for IBI so far, and nothing in this repository depends on receiving any.

## 6. Roadmap

The short version (full detail in [`../ROADMAP.md`](../ROADMAP.md)):

- **0.1.x — stabilise.** Fix defects reported from real use, verify the unverified list on the target hardware and on Linux Mint, publish benchmark results for the target CPU, improve error messages found through `ibi doctor`.
- **0.2 — everyday usability.** Packaging (PyPI, launcher scripts, optional tray icon), better streaming and stop controls in the UI, conversation export/import, a richer router for common tool intents, per-server MCP environment editing in settings, more plugin hooks (still opt-in and permissioned).
- **0.3 and beyond — evaluate, do not assume.** Stronger hybrid search if embeddings prove affordable on the target hardware; richer voice interaction (barge-in, configurable wake responses); an extension walkthrough/test harness. Anything that adds a dependency, a second model, or an animation without a measured benefit on a 16 GB CPU-only machine is out of scope.
- **Explicitly not planned:** cloud-only operation, telemetry or analytics, accounts, mobile apps, a GPU requirement, multi-user server mode, or features that cannot be tested on the target hardware.

## 7. How to verify this statement

```bash
git log --format="%h %an <%ae> %ad %s" --date=short      # 4ce2594 and 15e3f53 (upstream content), then IBI commits
git show --stat 4ce2594                                   # original S.A.R.A v5 (identical to the upstream root commit)
git show 15e3f53 -- README.md                             # the upstream README edit (same diff as upstream 4ce2594..6a0a77f)
git ls-tree 15e3f53 assets/                               # only banner.png; upstream's ZIP file is not in this repository
git show 95fd0d5 --stat                                   # legacy files removed, kept in history
git diff --stat 15e3f53..HEAD                             # scope of the rewrite
python -m pytest -q                                       # automated tests
python benchmarks/perf_probe.py --speech                  # measurements on your machine
```

I stand by the facts on this page. Where I have been uncertain (target-hardware performance, untested platforms, upstream intent behind the ZIP file), I have said so rather than guessing.
