# Configuration

IBI keeps everything it owns in one folder, **`IBI_HOME`**:

| Platform | Default `IBI_HOME` |
| --- | --- |
| Windows | `%APPDATA%\IBI` (usually `C:\Users\<you>\AppData\Roaming\IBI`) |
| Linux | `$XDG_CONFIG_HOME/ibi`, or `~/.config/ibi` |
| Any | Set `IBI_HOME`, or pass `--home DIR` / `ibi --home DIR <command>` |

Inside it:

| Path | Contents |
| --- | --- |
| `config.json` | all non-secret settings (created on first change; defaults are used until then) |
| `.env` | secrets: provider API keys and the optional fixed `IBI_API_TOKEN` |
| `ibi.db` | SQLite database: conversations, messages, tasks, executions, reminders, document index |
| `workspace/` | default working folder for `files_*` tools and `terminal_run` |
| `documents/` | the default folder searched by `docs_index` / `docs_search` and `ibi index` |
| `plugins/` | plugin folders (see [`plugins.md`](plugins.md)) |
| `logs/ibi.log` | rotating log file (secrets and tokens are redacted) |
| `screenshots/` | screenshots taken by `desktop_screenshot` and `browser_screenshot` |
| `tmp/` | temporary files (for example TTS output for the web UI) |
| `cache/` | reserved for cached data |
| `plugin-data/` | created by the example plugin; plugins may store their own data in `IBI_HOME` |

Back up `config.json`, `.env` and `ibi.db` to keep your setup. Delete the folder to reset IBI completely.

## How settings are changed

1. **Web UI → Settings** — writes to `config.json` through `PUT /api/settings` with validation. API keys are written to `.env` through `PUT /api/secrets/<NAME>` and are never returned (only variable names and whether a value is set).
2. **`config.json` by hand** — edit while IBI is not running. Changes made through the UI or API are validated strictly: unknown keys, wrong types and out-of-range numbers are rejected with a message naming the field. When loading `config.json` at start IBI is tolerant instead: a value of the wrong type or out of range is ignored and the default is used, so you will not lose the rest of your settings. A file that is not valid JSON is reported as an error.
3. **Environment variables** — applied on top of `config.json` at load time (see the list below). They are not written back.
4. **`ibi serve --host/--port`** — one-off overrides of the bind address for that run.

`config.json` is a single JSON object. Every section is optional; anything missing keeps its default.

```json
{
  "model": { "provider": "ollama", "name": "qwen2.5:1.5b", "num_ctx": 2048 },
  "permissions": { "policies": { "terminal": "deny" }, "overrides": { "files_write": "allow" } },
  "rag": { "roots": ["C:\\Users\\me\\Documents\\notes"], "auto_context": true },
  "speech": { "enabled": true, "stt_model": "tiny.en", "tts_backend": "auto" }
}
```

## Settings reference

### `server`

| Key | Default | Range / values | Meaning |
| --- | --- | --- | --- |
| `host` | `127.0.0.1` | hostname | Bind address for `ibi serve`. Non-loopback requires `allow_remote` and a fixed token. |
| `port` | `8765` | 1–65535 | Port for the web UI and API. |
| `open_browser` | `true` | bool | Open the default browser when `ibi serve` starts. |
| `allow_remote` | `false` | bool | Allow binding to a non-loopback address. Only effective with a fixed token. |
| `token` | `""` | string | Fixed API token. Stored in `.env` as `IBI_API_TOKEN` when set through the UI; when empty, a random token is generated each start. |

### `model`

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `provider` | `ollama` | provider name | Provider used for chat (`ollama` or a provider you added). |
| `name` | `qwen2.5:1.5b` | string | Model name as the provider knows it. |
| `temperature` | `0.3` | 0.0–2.0 | Sampling temperature. |
| `num_ctx` | `4096` | 256–32768 | Context window. Keep 2048–4096 on 16 GB machines; larger windows cost RAM and prompt-evaluation time on CPU. |
| `num_predict` | `384` | 32–4096 | Maximum reply tokens. Shorter is faster. |
| `keep_alive` | `5m` | string | How long Ollama keeps the model loaded after a request (`5m`, `30m`, `0` to unload immediately). |
| `max_history_messages` | `8` | 0–100 | How many previous messages are included in a prompt. |
| `max_history_chars` | `4000` | 500–100000 | Character budget for that history. |
| `max_tool_steps` | `3` | 0–10 | Maximum tool-call rounds per user message. |
| `max_tools_per_prompt` | `8` | 0–64 | Maximum tool schemas sent to the model per step (selected by keyword relevance to the request). |
| `timeout_sec` | `90` | 1–600 | Request timeout for LLM calls. Raise it for larger models on slow CPUs. |

### `providers`

A list of provider entries. The first entry is the default local Ollama provider.

```json
{ "name": "ollama", "type": "ollama", "base_url": "http://127.0.0.1:11434", "api_key_env": "", "enabled": true, "models": [] }
```

| Key | Meaning |
| --- | --- |
| `name` | Identifier used by `model.provider` and `ibi models`. |
| `type` | `ollama` or `openai_compatible`. |
| `base_url` | Base URL, e.g. `http://127.0.0.1:11434` or `https://api.example.com/v1`. |
| `api_key_env` | **Name** of the environment variable or `.env` key that holds the API key (for example `OPENAI_API_KEY`). The key itself never goes in `config.json`. |
| `enabled` | Whether the provider is used. |
| `models` | Optional list of model names shown in the picker. Ollama models are also listed live from `/api/tags`. |

When `privacy.local_only` is `true`, a provider whose `base_url` is not loopback (`127.0.0.1`, `localhost`, `::1`) is refused with an explanation. Turn `local_only` off only if you intend to send prompts to a remote service.

### `privacy`

| Key | Default | Meaning |
| --- | --- | --- |
| `local_only` | `true` | Refuse non-loopback LLM providers. |

### `permissions`

| Key | Default | Meaning |
| --- | --- | --- |
| `policies` | see below | One policy per category: `allow`, `ask` or `deny`. |
| `overrides` | `{}` | Per-tool policy keyed by exact tool name (for example `"browser_open": "deny"`). Takes priority over the category policy. |

Default policies:

| Category | Tools | Default |
| --- | --- | --- |
| `system` | `time_now`, `system_info` | `allow` |
| `web` | `web_search`, `web_fetch`, `weather_get` | `allow` |
| `docs` | `docs_index`, `docs_search` | `allow` |
| `reminders` | `reminders_add`, `reminders_list`, `reminders_complete` | `allow` |
| `files_read` | `files_list`, `files_read`, `files_search`, `code_outline` | `allow` |
| `files_write` | `files_write`, `files_edit` | `ask` |
| `desktop` | `desktop_open_app`, `desktop_screenshot`, `desktop_volume`, `desktop_brightness`, `desktop_media`, `desktop_type_text`, `web_open` | `ask` |
| `terminal` | `terminal_run` | `ask` |
| `browser` | all `browser_*` tools | `ask` |
| `mcp` | every tool from a connected MCP server | `ask` |
| `plugins` | every tool registered by a plugin | `ask` |

See [`permissions.md`](permissions.md).

### `files`

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `workspace` | `""` (means `<IBI_HOME>/workspace`) | path | Folder that `files_*` tools and `terminal_run` are confined to. |
| `max_read_bytes` | `200000` | 1024–10000000 | Largest file `files_read` returns. |
| `max_write_bytes` | `1000000` | 1024–10000000 | Largest content `files_write` / `files_edit` accept. |

### `terminal`

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `enabled` | `true` | bool | Allow `terminal_run` at all (still subject to its permission policy). |
| `timeout_sec` | `20` | 1–600 | Command timeout; the process tree is killed on expiry. |
| `max_output_chars` | `6000` | 200–100000 | Output is truncated beyond this. |
| `scrub_env` | `true` | bool | Remove environment variables with sensitive names (keys, tokens, passwords) before running the command. |

### `browser`

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `enabled` | `true` | bool | Allow the `browser_*` tools. |
| `headless` | `true` | bool | Run Chromium headless. |
| `timeout_ms` | `15000` | 500–120000 | Navigation / action timeout. |
| `viewport_width` | `1280` | 320–7680 | Viewport width. |
| `viewport_height` | `800` | 240–4320 | Viewport height. |

### `rag`

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `enabled` | `true` | bool | Enable local document indexing and search. |
| `auto_context` | `true` | bool | Add the best-matching passages from the index to each chat prompt. |
| `roots` | `[]` | list of paths | Folders that may be indexed. `<IBI_HOME>/documents` is always searched. |
| `chunk_chars` | `900` | 100–8000 | Target chunk size in characters. |
| `chunk_overlap` | `120` | 0–2000 | Overlap between consecutive chunks. |
| `max_file_bytes` | `2000000` | 1024–50000000 | Larger files are skipped and reported. |
| `top_k` | `4` | 1–20 | Passages returned per search / added as context. |
| `embeddings` | `false` | bool | Also embed chunks for hybrid search. **Loads a second Ollama model** (slower on 16 GB machines); off by default. |
| `embed_model` | `nomic-embed-text` | string | Embedding model used when `embeddings` is on. Pull it first: `ollama pull nomic-embed-text`. |

Supported files: `.txt`, `.md`, `.markdown`, `.rst`, `.log`, `.csv`, `.tsv`, `.py`, `.js`, `.mjs`, `.ts`, `.tsx`, `.jsx`, `.json`, `.yaml`, `.yml`, `.toml`, `.ini`, `.cfg`, `.env.example`, `.html`, `.htm`, `.xml`, `.tex`, `.sql`, `.sh`, `.bat`, `.ps1`, `.java`, `.c`, `.h`, `.cpp`, `.hpp`, `.cs`, `.go`, `.rs`, `.rb`, `.php`, `.css`, `.scss`, `.docx` and `.pdf` (PDF needs the `docs` extra). Virtualenvs, `node_modules`, `.git`, caches and build output are skipped.

### `speech`

| Key | Default | Range / values | Meaning |
| --- | --- | --- | --- |
| `enabled` | `false` | bool | Master switch for voice features in the UI. `ibi transcribe` / `ibi speak` / `ibi voice` work regardless when their dependencies are installed. |
| `stt_backend` | `faster-whisper` | `faster-whisper`, `none` | Speech recognition backend. |
| `stt_model` | `tiny.en` | faster-whisper model name | `tiny.en` (~75 MB) is fastest; `base.en` is more accurate and slower. |
| `stt_language` | `en` | language code | Transcription language. |
| `stt_compute_type` | `int8` | ctranslate2 compute type | `int8` is the right choice for CPUs without AVX-512. |
| `stt_cpu_threads` | `4` | 1–64 | Threads used by faster-whisper. |
| `tts_backend` | `auto` | `auto`, `sapi`, `piper`, `espeak-ng`, `none` | Speech synthesis. `auto` picks what is available: SAPI on Windows, Piper when `piper_model` is set, else `espeak-ng`. |
| `tts_voice` | `""` | string | Optional voice name for the backend. |
| `tts_rate` | `180` | 80–350 | Speaking rate for SAPI / espeak-ng. |
| `piper_model` | `""` | path | Path to a Piper `.onnx` voice model. |
| `wake_words` | `["ibi", "hey ibi", "hi ibi", "ok ibi"]` | list of phrases | Phrases that start a command in `ibi voice` (whole-word, case-insensitive). |
| `vad_threshold` | `0.02` | 0.001–0.5 | RMS level above which microphone input counts as speech. Raise it in a noisy room. |
| `silence_sec` | `1.2` | 0.2–10.0 | Silence after speech that ends the recording. |
| `max_record_sec` | `12` | 1–60 | Hard limit per utterance. |
| `sample_rate` | `16000` | 8000–48000 | Capture rate; 16 kHz is what Whisper uses. |

### `web`

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `enabled` | `true` | bool | Allow `web_search`, `web_fetch`, `weather_get`. |
| `user_agent` | `IBI-Assistant/0.1 (+local)` | string | User agent for outgoing web requests. |
| `timeout_sec` | `12` | 1–600 | Timeout for web requests. |
| `max_chars` | `5000` | 200–100000 | Maximum text returned from a fetched page. |
| `allow_localhost` | `false` | bool | Allow `web_fetch` to reach localhost/private addresses. Off to prevent SSRF; keep it off. |

### `mcp_servers`

A list of stdio MCP servers IBI connects to as a client:

```json
{
  "mcp_servers": [
    {
      "name": "filesystem",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:\\Users\\me\\notes"],
      "env": { "MY_TOKEN": "${MY_TOKEN}" },
      "enabled": true,
      "timeout_sec": 30
    }
  ]
}
```

| Key | Meaning |
| --- | --- |
| `name` | Short name (letters, digits, `_`, `-`); tools appear as `mcp_<name>_<tool>`. |
| `command` | Executable, or a command line with arguments. |
| `args` | Extra arguments. |
| `env` | Extra environment variables for the child process. Values of the form `${SECRET_NAME}` are resolved from `.env` / the environment, so the secret itself is not stored here. The parent environment is scrubbed of sensitive variables first. |
| `enabled` | Whether to connect at start. |
| `timeout_sec` | Per-request timeout. |

See [`mcp.md`](mcp.md).

### `plugins`

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `[]` | Names of plugins to load at start. Plugins not listed here are discovered but not imported. Managed by `ibi plugins load/unload` and Settings → Plugins. |
| `dirs` | `[]` | Extra folders to search for plugin directories, in addition to `<IBI_HOME>/plugins`. |

See [`plugins.md`](plugins.md).

### `ui`

| Key | Default | Values | Meaning |
| --- | --- | --- | --- |
| `theme` | `system` | `system`, `light`, `dark` | Initial theme of the web UI. The theme toggle in the UI changes the active theme in the browser; this setting is the default for new sessions. |

## Environment variables

Read at process start. None of these are required.

| Variable | Effect |
| --- | --- |
| `IBI_HOME` | Runtime folder (see above). `--home DIR` takes priority. |
| `IBI_MODEL` | Overrides `model.name`. |
| `IBI_PROVIDER` | Overrides `model.provider`. |
| `IBI_HOST` | Overrides `server.host`. |
| `IBI_PORT` | Overrides `server.port`. |
| `IBI_OPEN_BROWSER` | `true`/`false`: overrides `server.open_browser`. |
| `IBI_LOCAL_ONLY` | `true`/`false`: overrides `privacy.local_only`. |
| `IBI_THEME` | `system`, `light` or `dark`: overrides `ui.theme`. |
| `IBI_WORKSPACE` | Overrides `files.workspace`. |
| `IBI_NUM_CTX` | Overrides `model.num_ctx`. |
| `IBI_NUM_PREDICT` | Overrides `model.num_predict`. |
| `IBI_TIMEOUT_SEC` | Overrides `model.timeout_sec`. |
| `IBI_KEEP_ALIVE` | Overrides `model.keep_alive`. |
| `IBI_TTS_BACKEND` | Overrides `speech.tts_backend`. |
| `IBI_STT_MODEL` | Overrides `speech.stt_model`. |
| `IBI_PIPER_MODEL` | Overrides `speech.piper_model`. |
| `IBI_API_TOKEN` | Fixed API token for the web server. Required for `server.allow_remote`. |
| `IBI_OLLAMA_URL` | Only used by `benchmarks/perf_probe.py` as the default for `--ollama`. |

`.env.example` in the repository lists these with comments.

## Secrets

Secrets are key/value pairs in `<IBI_HOME>/.env` or in the process environment. Names must match `^[A-Z][A-Z0-9_]{1,63}$`. A real environment variable with the same name takes precedence over the value in `.env`. The file is written atomically with owner-only permissions where the OS supports it, and is git-ignored because it lives outside the repository.

- **Provider keys:** create the key in `.env` (for example `OPENAI_API_KEY=sk-...`), then add a provider in Settings → Providers & API keys whose `api_key_env` is `OPENAI_API_KEY`.
- **Web UI / API:** Settings → Providers & API keys lists stored secret *names*, with buttons to set, replace or delete a value. `PUT /api/secrets/<NAME>` with `{"value": "..."}` and `DELETE /api/secrets/<NAME>` do the same. Values are never returned by any endpoint.
- **Web server token:** Settings → Browser extension & API shows the URL and the current session token for the Chrome extension and other local tools.
- `.env` is git-ignored and lives outside the repository. Never commit it, paste keys into issues, or add the real keys to `config.json`.

## HTTP API settings endpoints

| Endpoint | Purpose |
| --- | --- |
| `GET /api/settings` | Returns the config with the server token removed and defaults filled in. |
| `PUT /api/settings` | Partial update; returns the sanitized config. Invalid values return `400` with the field name and the allowed range. |
| `GET /api/secrets` | Lists secret names (never values) and whether each is set. |
| `PUT /api/secrets/<NAME>` | Sets a secret in `.env`. |
| `DELETE /api/secrets/<NAME>` | Removes a secret. |

All API calls need the `X-IBI-Token` header (the token is shown in Settings → Browser extension & API, or printed when `IBI_API_TOKEN` is fixed). See [`../ARCHITECTURE.md`](../ARCHITECTURE.md) for the full route list.
