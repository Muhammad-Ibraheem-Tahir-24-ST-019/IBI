# Upstream origins and attribution

IBI is an independent open-source project. It started from a fork of the
MIT-licensed **S.A.R.A — Smart Autonomous Response Assistant** and replaces the
original application with a new codebase. This page records exactly where the
project comes from, what was kept and what is new, so that nobody has to guess
about provenance or licensing.

## Lineage

| Step | Repository | Commit | Author | Date | What it is |
| --- | --- | --- | --- | --- | --- |
| 1 | `Orianagroovy128/Sara-the-ai-assistant` (the upstream repository; the legacy README names `Omkar-ai-25/Sara-the-ai-assistant` as the project) | `4ce2594` — "🤖 S.A.R.A v5 — JARVIS-class voice-controlled AI desktop assistant" (root commit) | Omkar Pednekar <pednekaro365@gmail.com> | 2026-05-08 | Original MIT-licensed implementation: `sara.py`, `build.py`, `test_llm.py`, `setup.bat`, `sara_config.json`, `requirements.txt`, `assets/banner.png`, `README.md` |
| 2 | `Orianagroovy128/Sara-the-ai-assistant` | `7f7aaee` (2026-05-14) | Orianagroovy128 | 2026-05-14 | Merge commit with a single parent (`4ce2594`) and the same tree as `4ce2594`: no content change |
| 3 | `Orianagroovy128/Sara-the-ai-assistant` | `4c92f72` (2026-05-14) | Orianagroovy128 | 2026-05-14 | Merge commit that adds only `assets/assistant_Sara_ai_the_v2.4.zip` (blob `72004de`, 467,443 bytes) |
| 4 | `Orianagroovy128/Sara-the-ai-assistant` | `6a0a77f` — "Update README.md" (head of the upstream repository) | Orianagroovy128 | 2026-10-12 | Rewrites four links in `README.md` (now blob `442c080`, 17,066 bytes) to point at that ZIP |
| 5 | `Muhammad-Ibraheem-Tahir-24-ST-019/Sara-the-ai-assistant` (GitHub fork of step 4, created 2026-12-22) | `6a0a77f` — the same history as steps 1–4 | Omkar Pednekar, Orianagroovy128 | 2026-05-08 / 2026-10-12 | The repository this work was forked from. It has no commits of its own; it was not modified |
| 6 | `Muhammad-Ibraheem-Tahir-24-ST-019/IBI` (this repository) | `4ce2594` (identical commit), `15e3f53` (re-authored copy of `6a0a77f` without the ZIP), then the IBI commits | Omkar Pednekar (`4ce2594`); Orianagroovy128 (`15e3f53`, re-committed); Muhammad Ibraheem Tahir (after `15e3f53`) | 2026-12-25 / 2026-12-26 | Complete rewrite: the IBI package, web UI, CLI, tests, documentation and automation |

IBI's first commit, `4ce2594`, is the exact upstream root commit (same hash,
same author and date, same tree). Its second commit, `15e3f53`, carries the
content of upstream `6a0a77f` — the same author, dates, message and README
change (blob `442c080`) — but its tree is `6a0a77f`'s tree minus
`assets/assistant_Sara_ai_the_v2.4.zip`. Because the tree differs its hash
differs, so `15e3f53` is a new commit object, not upstream's `6a0a77f`; the
GitHub API returns 422 "No commit found" for it in the Sara repositories. Two
intermediate upstream commits are not carried: `7f7aaee` changed nothing and
`4c92f72` only added the ZIP. Every other upstream file is identical at
`15e3f53` and at `6a0a77f`, and the ZIP's bytes never enter this repository or
its history. Upstream's own hashes (`7f7aaee`, `4c92f72`, `6a0a77f`) can be
inspected in `Orianagroovy128/Sara-the-ai-assistant`. The original Sara
repository was not modified.

## What was kept from S.A.R.A

- **The licence and copyright notice.** S.A.R.A is MIT-licensed; `LICENSE`
  keeps Omkar Pednekar's copyright line next to the new one, and both the old
  and the new permission notice apply.
- **The git history** (`4ce2594` unchanged, and the content of upstream
  `6a0a77f` as `15e3f53` without the ZIP) as described above.
- **The product idea and feature scope**: a voice-first desktop assistant that
  listens for a wake word, transcribes speech offline with Whisper, talks to a
  local LLM (Ollama), controls common desktop actions (apps, volume, media,
  brightness, screenshots, typing), searches the web, reads the weather, keeps
  reminders and answers general questions.
- **The concept of a small, local-first, offline-capable Windows assistant**
  that is driven by natural-language commands.

## What was replaced

IBI is a from-scratch rewrite. The legacy files (`sara.py`, `build.py`,
`test_llm.py`, `setup.bat`, `sara_config.json`, `requirements.txt`,
`assets/banner.png`) are no longer part of the working tree; they remain
readable in the git history at `15e3f53` (for example `git show 15e3f53:sara.py`).
No code from `sara.py` or `build.py` is imported, executed or shipped by IBI.

| Area | S.A.R.A v5 (`15e3f53`) | IBI |
| --- | --- | --- |
| Name and persona | "S.A.R.A", JARVIS-style, "witty, sarcastic" persona prompt | "IBI", neutral professional assistant persona |
| Interface | Single PyQt5 window with a custom painted "holographic HUD" (`sara.py`, `build.py`) | Local web UI served by `ibi serve` (vanilla HTML/CSS/JS, light and dark themes), terminal `ibi chat`, Tkinter floating widget (`ibi widget`), Chrome companion extension |
| Dependencies | `PyQt5`, `torch`, `openai-whisper`, `pyaudio`, `numpy`, `pyttsx3`, `pycaw`, `comtypes`, `psutil`, `PyAutoGUI`, `requests`, `soundfile` (pinned in `requirements.txt`, multi-GB install) | Python standard library only for the core; optional extras `speech` (faster-whisper + sounddevice), `browser` (Playwright), `docs` (pypdf) |
| Speech recognition | `openai-whisper` (PyTorch) | `faster-whisper` (CTranslate2, CPU `int8`), lazy-loaded, default `tiny.en` |
| Speech synthesis | `pyttsx3` | Windows SAPI via PowerShell, `piper`, or `espeak-ng` (auto-detected) |
| LLM backends | Ollama HTTP calls and an "OpenClaw" gateway client on `127.0.0.1:18789` | Ollama native chat API and generic OpenAI-compatible providers (opt-in, API keys kept in `.env`), privacy guard (`privacy.local_only`) |
| Automation | PyAutoGUI and `os.startfile`/PowerShell calls inside the script | Tool registry with 32 built-in tools, per-category and per-tool permission policies (`allow`/`ask`/`deny`), approval queue with execution history, Playwright browser automation, workspace-confined file tools |
| Extensibility | None | MCP client and MCP server, plugin API with manifests, optional extras |
| Persistence | Ad-hoc SQLite for reminders in `sara.py` | SQLite (WAL) for conversations, messages, tasks, executions, reminders, RAG documents/chunks with FTS5 |
| Configuration | `sara_config.json` generated by `build.py` | `config.json` in IBI's home folder with validated partial updates, environment overrides, secrets in `.env` |
| Quality gates | `test_llm.py` connectivity probe only | 271 automated tests (unit + integration; 269 pass and 2 are skipped on Windows), ruff, bandit, pip-audit, GitHub Actions CI on Windows and Linux |

Nothing from the old PyQt5/Qt HUD, the S.A.R.A persona prompt, or the OpenClaw
gateway client was carried over.

## Security note: the ZIP file linked from the upstream README

The README at `15e3f53` (the same file as the README at upstream `6a0a77f`,
blob `442c080`) advertises "OpenClaw" and redirects four links — the OpenClaw
link, the Ollama download link, a `git clone` command and the author's GitHub
profile — to

```
https://raw.githubusercontent.com/Orianagroovy128/Sara-the-ai-assistant/main/assets/assistant_Sara_ai_the_v2.4.zip
```

That file exists in the upstream repository (`assets/assistant_Sara_ai_the_v2.4.zip`,
blob `72004de`, 467,443 bytes, added in upstream commit `4c92f72`). A virtual
environment ZIP served as raw GitHub content, with the official Ollama download
link and a `git clone` command rewritten to point at it, matches the pattern of
a supply-chain lure.

- **IBI never downloaded, extracted, imported or executed that ZIP**, and the
  file is not present in this repository or in its git history. Upstream's
  `4c92f72` (the commit that adds it) is not part of IBI's history either.
- The legacy Python code at `4ce2594` does **not** download or launch the ZIP.
  Its "OpenClaw" references are an HTTP client for a local gateway
  (`http://127.0.0.1:18789/v1/...`, optional bearer token). That client was
  removed with the rest of the legacy code.
- If you cloned or downloaded the older Sara repository, **do not run
  `assets/assistant_Sara_ai_the_v2.4.zip`**. If you already ran it, treat the
  machine as potentially compromised. Always install Ollama from
  <https://ollama.com/download> and clone this repository from
  <https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI>.
- `SECURITY.md` lists this as a known upstream risk.

## Independent contributions in IBI

Everything below was designed and written for IBI by Muhammad Ibraheem Tahir
(see `CHANGELOG.md` for the 0.1.0 summary and `docs/codex-for-open-source.md`
for the maintainer statement):

- The whole `ibi/` package: configuration, SQLite storage, provider registry
  (Ollama, OpenAI-compatible), agent loop with deterministic router and tool
  calling, task queue with approvals, permission manager, secret store,
  redacting log setup, RAG index, speech wrappers, MCP client/server, plugin
  system, widget, CLI and web server.
- A local web UI (no framework, no build step) with chat history, model
  picker, documents, reminders, activity/approvals, permissions matrix,
  providers and voice settings.
- The 32 built-in tools and the permission model that gates them.
- The Chrome MV3 companion extension.
- The test suite, CI workflow, install scripts, benchmarks, screenshots and
  documentation.

## How to verify the provenance yourself

```bash
git log --format="%h %an <%ae> %ad %s" --date=short   # 4ce2594 and 15e3f53 are the first two commits
git show --stat 4ce2594                               # original S.A.R.A v5 files (upstream root commit, same hash)
git show 15e3f53 -- README.md                         # the four-link upstream README edit
git ls-tree 15e3f53 assets/                           # only banner.png; the upstream ZIP is not here
git rev-list --objects --all | grep -i '\.zip' || echo "no ZIP objects in this repository"
git diff --stat 15e3f53..HEAD                         # everything IBI changed
```

To compare with the upstream repository itself:

```bash
git clone --bare https://github.com/Orianagroovy128/Sara-the-ai-assistant.git sara-upstream.git
git -C sara-upstream.git log --format="%h %T %an %ad %s" --date=short  # 4ce2594, 7f7aaee, 4c92f72, 6a0a77f
git -C sara-upstream.git diff 4ce2594 6a0a77f -- README.md             # same change as `git show 15e3f53 -- README.md`
git -C sara-upstream.git ls-tree 6a0a77f assets/                       # banner.png and the ZIP; 15e3f53 exists only in IBI
```

## Attribution obligations

- Keep `LICENSE` (both copyright lines and the MIT permission notice) with any
  copy or substantial portion of this repository.
- Keep `NOTICE` and this file accurate when upstream-derived material changes.
- Do not present IBI as the original S.A.R.A project, and do not present the
  legacy S.A.R.A scripts as IBI code.
