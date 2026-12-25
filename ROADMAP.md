# Roadmap

IBI is pre-1.0 and maintained by one person, so this roadmap is a statement of priorities, not a schedule. There are no target dates. Items move when they are implemented, tested and documented; anything untested stays listed as untested in the [README](README.md).

The guiding constraint for every item: **it must make IBI better on a 16 GB, CPU-only, 5th-generation i7 machine**, and it must be testable there. Features that only shine on a GPU, need a cloud account, or add a dependency without a measured benefit are out of scope.

## Where 0.1.x stands

0.1.0 is the first public release and 0.1.1 a small patch on top of it: a standard-library-only core, a local web UI, 32 permissioned tools, local and OpenAI-compatible model providers, offline speech (faster-whisper STT, SAPI/Piper/espeak-ng TTS), document indexing with BM25 search, MCP server and client, plugins, a Tk widget, a Chrome MV3 companion extension, Windows and Linux install scripts, and a 271-test suite. See [CHANGELOG.md](CHANGELOG.md) for the full list and [docs/codex-for-open-source.md](docs/codex-for-open-source.md) for the honest verified / not-verified split.

## 0.1.x — stabilise

The first job after a first release is to make what exists trustworthy on real machines.

- **Fix defects reported from real use**, especially install problems on Windows 11 and Linux Mint and anything `ibi doctor` does not catch.
- **Verify on the target hardware.** Run `benchmarks/perf_probe.py` on a 5th-generation i7 with 16 GB DDR3, publish the results next to the existing i7-1355U numbers, and adjust defaults (`num_ctx`, `num_predict`, tool count) if the measurements justify it.
- **Walk through the untested list and shrink it.** In rough order of value:
  1. the Chrome extension inside a real Chrome profile (popup, page/selection context, approvals, options page);
  2. Linux Mint desktop actions (`xdotool`, `amixer`/`pactl`, `brightnessctl`, `playerctl`, screenshot tools) and `espeak-ng` / Piper audio output;
  3. real-microphone voice mode and wake-word reliability, and improving `docs/hardware.md` with what was learned;
  4. desktop volume, brightness, media keys, app launching and synthetic typing, tested interactively;
  5. cloud OpenAI-compatible endpoints, clearly labelled as third-party tested.
- **Improve error messages and recovery** found through `ibi doctor`, the logs and issue reports (for example clearer guidance when Ollama is not running or a model is not pulled).
- **Small correctness and security fixes**, with a regression test each time.

Patch releases in this series should not change the database schema or settings format.

## 0.2 — everyday usability

Once the core is trusted, make it pleasant to use every day without adding weight.

- **Packaging:** publish to PyPI, add a simple launcher (Start Menu entry on Windows, `.desktop` file on Linux), and evaluate an optional tray icon that stays out of the way.
- **Web UI:** cancel/stop a streaming reply from the UI, regenerate the last reply, export and import a conversation, easier editing of MCP servers including `env` in Settings (without storing secret values in `config.json`), and clearing the execution history.
- **Router:** cover more common tool intents deterministically ("open X", "search my documents for Y", "remind me…") so that fewer requests need a model turn; keep it fast and unit-tested.
- **RAG:** a document-folder picker in Settings, incremental indexing of only changed files, and clearer index status.
- **MCP client:** HTTP/SSE transport and a reconnect that does not require restarting all servers, if a lightweight implementation is possible.
- **Plugins:** more hooks (for example a plugin-supplied router intent and a settings section), still opt-in and permissioned; a second example plugin.
- **Voice:** configurable push-to-talk and spoken-reply settings from the UI; Windows SAPI and Piper voice selection.

## 0.3 and beyond — evaluate, do not assume

These are ideas worth testing on the target hardware before committing to them:

- **Hybrid search** using embeddings, if an embedding model can be afforded in RAM next to the chat model on 16 GB (off by default today).
- **Richer voice interaction** such as barge-in or interruptible speech, if it does not make the voice loop fragile.
- **Extension testing:** an automated harness or a documented manual checklist for the companion extension.
- **A migration path for the database schema** before 1.0, so pre-1.0 databases upgrade without deleting `ibi.db`.
- **A small local image or screen-understanding feature** only if a lightweight model is usable on CPU within the same one-model-at-a-time rule; otherwise not planned.
- **Localisation** of the web UI and CLI if there is real demand.

## Explicitly not planned

- **Cloud-only operation.** Local models are the primary path; cloud providers are optional and refused while `privacy.local_only` is true.
- **Telemetry, analytics or "phone home" update checks.** Reports go to the user's chosen provider and nowhere else.
- **User accounts, a hosted service or multi-user server mode.** IBI is a single-user assistant on your own machine.
- **Mobile apps.**
- **A GPU requirement** or features that only work with one.
- **Subscriptions, paid tiers or a cloud sync service.**
- **Features that cannot be tested on the target hardware.** If it cannot be verified on the machines this project targets, it does not ship as "supported".
- **Supporting every OS.** Windows 11 and Linux Mint are the targets; macOS desktop actions are not implemented, and Windows 10 is untested.

## How to influence the roadmap

- Open an issue or a [discussion](https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI/discussions) describing the problem you are trying to solve on your machine — the use case matters more than the proposed solution.
- Submit a benchmark from your hardware: `python benchmarks/perf_probe.py --speech --json benchmarks/my_machine.json` (see [docs/hardware.md](docs/hardware.md)).
- Send a focused pull request; see [CONTRIBUTING.md](CONTRIBUTING.md). A tested, small change moves an item along much faster than a large one.
- If a roadmap item affects you and you have hardware or experience to test it on, say so in the relevant issue — that is the main reason items stay in "evaluate" or "not verified".
