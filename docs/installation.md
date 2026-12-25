# Installation

IBI runs from a clone of the repository with Python's standard virtual environment. There is no PyPI package and no standalone installer yet.

## Requirements

| | |
| --- | --- |
| OS | Windows 11, or a modern Linux desktop (developed against Linux Mint 22 / Ubuntu 24.04) |
| Python | 3.10 or newer; 3.12 is recommended and is what the screenshots and benchmarks used |
| Model runtime | [Ollama](https://ollama.com/download) for local models |
| Git | to clone the repository |
| Optional | a microphone and speakers for voice features; Chromium is downloaded by the install scripts for browser automation |

The core of IBI has **no** third-party Python dependencies. Everything else is an extra that you can skip:

| Extra | Installs | Enables |
| --- | --- | --- |
| *(none)* | nothing | chat, local search, files, terminal, desktop actions, web tools, reminders, MCP server/client, plugins, web UI, widget |
| `speech` | `faster-whisper`, `av`, `sounddevice` | `ibi transcribe`, `ibi speak`, `ibi voice`, the UI microphone and speaker buttons, the extension microphone |
| `browser` | `playwright` (+ Chromium) | the `browser_*` tools |
| `docs` | `pypdf` | indexing PDF files (DOCX, text, Markdown and code work without it) |
| `dev` | `pytest`, `pytest-cov`, `ruff`, `bandit`, `pip-audit` | running the test suite and linters |
| `all` | all of the above | everything |

## 1. Install Ollama and a model

Install Ollama from the official site only: <https://ollama.com/download>. Then pull a small model:

```bash
ollama pull qwen2.5:1.5b      # ~1 GB, the default; good balance for 16 GB machines
# or, on the slowest machines:
ollama pull qwen2.5:0.5b      # ~400 MB, faster but noticeably less capable
```

IBI talks to Ollama at `http://127.0.0.1:11434`. It does not download models for you; `ibi doctor` tells you if the configured model is missing.

## 2. Install IBI

### Windows (PowerShell 5.1 or newer)

```powershell
git clone https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI.git
cd IBI
powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1
```

The script:

1. finds Python 3.12, 3.11, 3.10 or `python` (whichever exists and is new enough);
2. creates `.venv` in the repository root (skip with `-VenvDir C:\path\to\venv`);
3. upgrades pip and installs IBI in editable mode with the `speech`, `browser` and `docs` extras;
4. runs `python -m playwright install chromium` (a failure here is a warning, not an error — only the `browser_*` tools need it);
5. prints the next steps.

Add `-Minimal` to install the zero-dependency core only. Add `-DryRun` to print the commands without running them.

Then, in the same PowerShell window:

```powershell
.venv\Scripts\Activate.ps1
ibi doctor
ibi serve
```

If PowerShell refuses to run the script because of execution policy, either pass `-ExecutionPolicy Bypass` as shown, or run the manual steps below.

### Linux (bash)

```bash
git clone https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI.git
cd IBI
bash scripts/install_linux.sh
```

The script finds `python3.12`, `3.11`, `3.10` or `python3`, creates `.venv`, installs `-e ".[speech,browser,docs]"`, runs `python -m playwright install chromium` (non-fatal), and prints hints for the system packages below. Options: `--minimal` (core only), `--venv DIR`, `--dry-run`, `-h`.

System packages that the optional features use on Linux Mint / Ubuntu (install what you need):

```bash
sudo apt install python3-venv python3-pip git

# audio capture + speech
sudo apt install libportaudio2 portaudio19-dev        # sounddevice / microphone
sudo apt install espeak-ng                             # offline TTS fallback (piper is optional)

# desktop actions
sudo apt install alsa-utils                            # amixer (volume)
sudo apt install playerctl                             # media keys
sudo apt install brightnessctl                         # screen brightness
sudo apt install xdotool                               # synthetic typing
sudo apt install scrot                                 # screenshots (gnome-screenshot or grim also work)

# Playwright's Chromium needs a few shared libraries on minimal systems
sudo apt install libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libxcomposite1 libxdamage1 libxrandr2 libgbm1 libxkbcommon0 libpango-1.0-0 libcairo2 libasound2
```

`python -m playwright install-deps chromium` can install the Chromium libraries for you on Debian/Ubuntu derivatives, but it uses `apt` with `sudo`.

Then:

```bash
source .venv/bin/activate
ibi doctor
ibi serve
```

### Manual install (any platform)

```bash
git clone https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI.git
cd IBI
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# Linux:   source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[speech,browser,docs]"     # or: pip install -e .
python -m playwright install chromium       # only for browser_* tools
```

Editable mode (`-e`) is what the scripts use so that `git pull` updates the installed code. A non-editable `pip install ".[speech,browser,docs]"` also works.

### Optional: Piper voices (offline TTS on Linux)

`piper` is not installed by any extra. If you want a natural-sounding offline voice on Linux:

1. install the `piper-tts` package or binary for your distribution (see the Piper project's releases);
2. download a voice model (`.onnx` plus its `.onnx.json`);
3. set `speech.piper_model` in settings to the `.onnx` path, and optionally `speech.tts_backend` to `piper` (or leave `auto`, which prefers Piper when a model is configured).

Windows does not need this: SAPI speech is built into Windows and is used automatically.

## 3. Check the installation

```bash
ibi doctor
```

It prints a line per check — Python version, IBI home, Ollama reachability, the configured model, installed models, speech (STT/TTS backends), browser automation (Playwright, Chromium), PDF support, workspace folder, and count of tools/plugins/MCP servers. Anything missing is reported with the command that fixes it. `ibi doctor --json` gives the same as JSON.

## 4. First run

```bash
ibi serve
```

This starts the local web UI on <http://127.0.0.1:8765> and opens it in your default browser (`--no-browser` disables that). The UI is authenticated with a random per-session token that is injected into the page automatically.

- Ask something in the chat box. Simple questions like "what time is it?" are answered by the router without a model; everything else goes to the model.
- Open **Settings** to choose a model, change the theme, permissions, workspace folder, providers, voice and integrations.
- Open **Documents** to add a folder and index it, then ask a question about its contents.
- Open **Activity** to see queued approvals ("ask" tools) and the execution history.

Terminal-only usage:

```bash
ibi ask "Summarise the first paragraph of notes.txt"
ibi chat                        # interactive, approvals inline
ibi index ~/Documents/notes     # index a folder (only folders inside rag.roots are accepted)
ibi search "compost schedule"
```

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `ibi doctor` says Ollama is not reachable | Ollama is not running. Start the Ollama app or `ollama serve`, then check `curl http://127.0.0.1:11434/api/version`. |
| Model not found / 404 from Ollama | Pull it: `ollama pull qwen2.5:1.5b`, or select an installed model with `ibi models list` and `ibi models use NAME`. |
| `ibi: command not found` | The virtual environment is not active. Activate `.venv` (`.venv\Scripts\Activate.ps1` or `source .venv/bin/activate`), or run `python -m ibi`. |
| Browser tools say Playwright is not installed | `pip install -e ".[browser]"` and then `python -m playwright install chromium`. |
| Browser tools say Chromium is not installed | `python -m playwright install chromium` (and on Linux the shared libraries listed above). |
| `Offline speech recognition is not available` | Install the speech extra: `pip install -e ".[speech]"`. The first transcription downloads the faster-whisper model (`tiny.en`, about 78 MB) from Hugging Face once, then works offline. |
| Microphone capture needs sounddevice | `pip install -e ".[speech]"`. On Linux also install `libportaudio2` and make sure your user can record (usually the `audio` group). |
| No speech synthesis backend found | Windows has SAPI built in. On Linux install `espeak-ng` (or configure Piper, see above). Speech is optional; everything else works without it. |
| Port 8765 already in use | Another IBI is running, or use `ibi serve --port 8766`, or set `IBI_PORT`. |
| Browser did not open | Open the URL printed in the terminal yourself; the token is in the URL fragment/meta of that page, so do not copy the address bar from an old tab. |
| `Could not reach https://…: certificate verify failed` in `web_fetch` | A local TLS-inspecting proxy or missing CA certificates on the machine. Python uses the system trust store; install your proxy's CA or bypass the proxy for IBI. This is an environment issue, not an IBI setting (IBI never disables certificate verification). |
| `Approval needed` and nothing happens | That tool is policy `ask`. Approve it in the web UI (Activity), the widget, or `ibi chat`; or change the policy in Settings → Permissions. |
| `… is outside the configured document folders` | Add the folder to `rag.roots` (Settings, or `ibi index` with a path inside a configured root). |
| `… is outside the workspace` | File tools only touch `files.workspace`. Set it in Settings → Workspace & safety limits, or move the file into it. |
| Linux: volume/brightness/media/typing tool says a CLI is missing | Install the tool named in the error (`amixer`, `playerctl`, `brightnessctl`, `xdotool`, `scrot`). |
| PowerShell refuses `install_windows.ps1` | Run `powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1`, or follow the manual install steps. |

If a problem persists, run `ibi doctor --json`, collect the last lines of `<IBI_HOME>/logs/ibi.log`, and open an issue using the bug report template. Remove anything personal before posting.

## Updating and uninstalling

- **Update:** `git pull`, then (with the venv active) `pip install -e ".[speech,browser,docs]"` if dependencies changed. Missing tables are created automatically on start; there is no migration system for changed columns yet, so if a pre-1.0 upgrade fails with a database error, close IBI and delete `ibi.db` in `<IBI_HOME>` (this removes conversations, tasks, reminders and the document index).
- **Uninstall:** delete the repository folder and the runtime folder `<IBI_HOME>` (`%APPDATA%\IBI` on Windows, `~/.config/ibi` on Linux). This removes conversations, settings, secrets, the index and logs. Nothing is written elsewhere except Ollama's own models and the `~/.cache` Playwright browser download.

## Where files go

| Path | Contents |
| --- | --- |
| repository | source code, tests, scripts, docs |
| `.venv/` in the repository | Python virtual environment (git-ignored) |
| `%APPDATA%\IBI` / `~/.config/ibi` (`IBI_HOME`) | `config.json`, `.env` secrets, `ibi.db`, `documents/`, `workspace/`, `plugins/`, `logs/`, `screenshots/`, `tmp/`, `cache/` |
| `%LOCALAPPDATA%\ms-playwright` / `~/.cache/ms-playwright` | Chromium downloaded by Playwright |
| `~/.ollama` | Ollama models |
| `~/.cache/huggingface` | faster-whisper model files after first use |

See [`configuration.md`](configuration.md) for every setting.
