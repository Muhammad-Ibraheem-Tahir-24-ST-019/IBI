# Hardware guide

IBI is built for machines that are usually considered too old for modern AI assistants:

| | Target |
| --- | --- |
| CPU | Intel Core i7, 5th generation (dual-core / 4 threads, Haswell/Broadwell class) |
| RAM | 16 GB DDR3 |
| GPU | integrated Intel HD graphics only — no CUDA, no Vulkan offload |
| OS | Windows 11 or Linux Mint |
| Disk | a few GB free (models, Chromium, Python packages) |

The target hardware was **not available** for measurement. All numbers in [`benchmarks/RESULTS.md`](../benchmarks/RESULTS.md) come from a 13th-generation Core i7-1355U with 16 GB RAM running Windows 11 with Ollama on the CPU (`vram_mb: 0`). That CPU is substantially faster than a 5th-generation mobile i7, so treat the LLM and speech figures as a best case and reproduce them on your machine with the included probe.

## What is measured, and what it means on a slow CPU

| Part of IBI | Measured on the dev machine | Likely on a 5th-gen i7 |
| --- | --- | --- |
| IBI process memory (idle) | 39 MB RSS | close — Python + SQLite are mostly deterministic |
| Deterministic router reply ("what time is it?") | 19 ms median | close (tens of ms); no model involved |
| Document search (FTS5, 160 chunks) | 1.7 ms median | close (a few ms) |
| Indexing 40 files (124 KB) | 0.49 s | a few times slower — dominated by Python and disk |
| LLM reply, warm, prompt cached (`qwen2.5:1.5b`) | 2.3 s (~11.5 tokens/s) | slower, roughly in proportion to single-thread CPU speed |
| LLM reply, cold (load model + first prompt) | 15 s | slower; model load and prompt evaluation dominate |
| LLM reply, warm process but uncached prompt | 11.8 s first, then ~1.5 s | slower |
| Ollama memory while the model is loaded | ~1.1 GB (CPU) | similar |
| Whisper `tiny.en` transcription | 4.9 s cold / 1.1 s warm | slower; cold time includes loading the model |
| IBI process memory with Whisper loaded | 129 MB RSS | similar |

The important takeaway: **everything except generation runs in milliseconds to a couple of seconds**, and generation speed is set by the model size and the CPU. That is why IBI keeps the context small, limits reply length, uses a deterministic router and sends only a handful of tool schemas per step.

## Model choices

| Model | Disk size (Ollama) | When to use |
| --- | --- | --- |
| `qwen2.5:1.5b` (default) | ~986 MB | The recommended balance for a 16 GB machine. It follows the tool-calling format well enough for IBI's small toolset and answers naturally. This is the model used in the benchmarks. |
| `qwen2.5:0.5b` | ~398 MB | The fastest option, for the slowest CPUs or when memory is tight. Expect weaker tool selection, shorter and simpler answers and more router misses (more requests reaching the LLM). Installed on the dev machine but not benchmarked. |
| `llama3.2:3b` | ~2.0 GB | More capable, but noticeably slower on CPU and uses about twice the memory. Installed on the dev machine but not benchmarked. Only choose it if the router and direct tools handle most of what you do. |
| `nomic-embed-text` (optional) | not installed on the benchmark machine | Only if you enable `rag.embeddings` for hybrid search. It is a **second model**: indexing and search load it alongside the chat model. Off by default. Not benchmarked. |

Rules that keep a 16 GB machine comfortable:

- **Keep one chat model loaded.** `ibi models unload` frees the model; `model.keep_alive` (default `5m`) controls how long Ollama keeps it after the last request. Set it to `0` to unload after every reply, or `30m` to avoid reloading during a working session.
- **Do not keep a browser open on top of two models.** Chromium with ten tabs can take more RAM than the model.
- **Check what Ollama holds:** `ibi models list` shows installed models and what `/api/ps` reports as loaded (name, size, context).

## Settings for slow hardware

The defaults are already tuned for 16 GB. On a 5th-generation i7, these are the knobs that matter most, in order:

| Setting | Default | Try on the target | Effect |
| --- | --- | --- | --- |
| `model.name` | `qwen2.5:1.5b` | `qwen2.5:0.5b` if it is too slow | Fewer parameters → faster generation, less RAM |
| `model.num_ctx` | `4096` | `2048` | Smaller KV cache and shorter prompt evaluation; enough for a short chat plus four passages |
| `model.num_predict` | `384` | `192`–`256` | Caps reply length; the single biggest lever on worst-case latency |
| `model.max_history_messages` / `max_history_chars` | `8` / `4000` | `6` / `2500` | Less prompt to re-evaluate every turn |
| `model.max_tools_per_prompt` | `8` | `5`–`6` | Fewer tool schemas in the prompt; slightly higher chance the right tool is not offered |
| `model.max_tool_steps` | `3` | `2` | Caps multi-step tool use |
| `model.keep_alive` | `5m` | `30m` or `0` | Avoid repeated cold loads, or free RAM between uses |
| `model.timeout_sec` | `90` | `180`–`300` | Only needed if large models time out on the first, prompt-heavy request |
| `rag.top_k` | `4` | `3` | Fewer passages in the prompt |
| `rag.embeddings` | `false` | leave `false` | Avoids loading a second model |
| `rag.chunk_chars` | `900` | `700` | Smaller index entries; faster indexing |
| `speech.stt_model` | `tiny.en` | `tiny.en` | The smallest Whisper; `base.en` is slower and uses more RAM |
| `speech.stt_cpu_threads` | `4` | number of physical cores | Matches the hardware; more threads than cores slows transcription |
| `speech.vad_threshold` / `silence_sec` | `0.02` / `1.2` | tune to your room/mic | Avoids recording silence or cutting you off |
| `browser.headless` | `true` | `true` | Headless Chromium uses less memory; close it when not using browser tools |

Tips:

- **Use direct commands for simple things.** "What time is it?", reminders, "index my notes" and "search my documents for …" are handled by the router or a single tool call without a long model turn.
- **Prefer the web UI or widget for approvals** rather than long chats; a pending approval does not require the model to stay loaded.
- **`web_search` and `web_fetch` bring data into the prompt.** Ask for short answers if you only need a summary.
- **Keep the workspace and document folders lean.** The index is fast, but `docs_index` scans every run; index only what you need.
- **Windows power plan:** when plugged in, use "Best performance" or at least "Balanced" to avoid aggressive downclocking during a long first prompt. **Linux Mint:** a `powersave` CPU governor noticeably slows prompt evaluation; `schedutil` or `performance` is better when plugged in.
- **Don't run two Ollama requests at once.** The task worker executes one approved task at a time; avoid running another Ollama client while chatting, so the model is not reloaded back and forth.

## Measuring your own machine

The probe uses only the standard library and runs entirely through IBI's own code, with a temporary `IBI_HOME` (your data is not touched):

```bash
# from the repository root, venv active, Ollama running with qwen2.5:1.5b pulled
python benchmarks/perf_probe.py --speech --json benchmarks/my_machine.json
```

It reports:

- **environment**: CPU name, core count, OS, Python, IBI version, Ollama version, the `num_ctx` / `num_predict` used;
- **`process_rss_after_import_mb`**, **`…_after_llm_mb`**, **`…_after_rag_mb`**, **`…_after_speech_mb`**: resident memory of the IBI process at each stage (Windows and Linux);
- **`router`**: timings for six deterministic replies through the full agent path;
- **`llm`**: cold request (the probe unloads the model first), warm runs, tokens and tokens/s reported by Ollama, and what `/api/ps` says is loaded afterwards;
- **`rag`**: indexing time and chunk count for 40 synthetic documents, five search queries with their timings and hit counts;
- **`speech`** (`--speech`): TTS time and WAV size, Whisper cold and warm transcription time, and whether the transcript matches the source sentence;
- **`embeddings`** (`--embeddings`): only if `nomic-embed-text` is already pulled; otherwise reports it as skipped.

Options: `--model NAME`, `--num-ctx N`, `--num-predict N`, `--runs N`, `--docs N`, `--ollama URL`, `--json FILE`, `--keep-home`.

### Reporting your numbers

Benchmark results from the target hardware (or any 16 GB machine) are very welcome — open a discussion or an issue titled "Benchmark: <CPU>" with the JSON report attached. Do not include personal paths or machine names that you do not want public; the probe only records the CPU model string, core count, OS and IBI/Ollama versions.

## Disk and download footprint

| Item | Size | When it is downloaded |
| --- | --- | --- |
| IBI source + virtualenv with `speech,browser,docs` | not measured separately; dominated by `faster-whisper`'s dependencies (`ctranslate2`, `onnxruntime`, `av`, `tokenizers`) | at install |
| IBI core only (no extras) | Python standard library only | at install |
| Playwright Chromium | a few hundred MB | `python -m playwright install chromium` |
| faster-whisper `tiny.en` model | about 78 MB | first transcription (cached in `~/.cache/huggingface`) |
| `qwen2.5:1.5b` | ~986 MB | `ollama pull` |
| Optional `nomic-embed-text` | depends on the tag you pull | `ollama pull` when enabling RAG embeddings |

`pip install -e .` (core only) is a good choice if you only need chat, local search, file tools, the web UI and MCP: it installs nothing outside Python itself.

## Known hardware-related limitations

- No GPU acceleration is configured or tested. Ollama will use a GPU if your machine has one and it supports it, but IBI's defaults (`num_ctx`, single-model policy) assume there is none.
- ARM devices, macOS and 32-bit systems were not tested.
- No quantised Whisper other than faster-whisper's `int8` compute type; a model larger than `small.en` is not recommended on 16 GB without a GPU.
