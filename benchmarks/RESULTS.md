# Benchmark results

Raw numbers from `benchmarks/perf_probe.py`, run without modification to IBI.
Re-run it on your own machine before comparing: `python benchmarks/perf_probe.py --speech`.

## Machine used for these numbers

| | |
| --- | --- |
| CPU | 13th Gen Intel Core i7-1355U (10 cores / 12 threads, mobile) |
| RAM | 16 GB |
| GPU | Integrated Intel Iris Xe, **not used** for inference (`vram_mb: 0`) |
| OS | Windows 11 |
| Python | 3.12.3 (CPython) |
| IBI | 0.1.0 |
| Ollama | 0.33.1 |
| Model | `qwen2.5:1.5b` (986 MB on disk), `num_ctx` 2048, `num_predict` 200 |
| Date | 2026-12-26 |

> **This is not the target hardware.** The project targets a 5th-generation
> Intel Core i7 with 16 GB DDR3 and integrated graphics. No machine with that
> CPU was available, and these numbers were recorded on a newer, faster CPU
> (i7-1355U). Expect the LLM and speech figures to be slower on the target;
> the router, RAG and memory footprint figures are dominated by Python and
> SQLite and should be close. The probe has not been run on the target
> hardware yet; `docs/hardware.md` explains what to measure there.

Raw report: [`results-2026-12-26.json`](results-2026-12-26.json).

## Results

| Measurement | Result | Notes |
| --- | --- | --- |
| IBI process RSS, idle (CLI/agent imported) | **39.0 MB** | `ibi serve` is the same Python process plus the HTTP thread |
| Deterministic router reply ("What time is it?") | **19 ms median** (15–31 ms, 6 runs) | No model involved; runs through the agent, SQLite history and tool execution |
| LLM cold request (`qwen2.5:1.5b`, model unloaded first) | **15.0 s** | Includes 3.75 s loading the model; 22 generated tokens at 14.1 tok/s; includes prompt evaluation of the system prompt and tool schemas |
| LLM warm requests | **2.27 s median** (2.09–2.31 s, 3 runs) | ~22 generated tokens at 11.5 tok/s with the prompt prefix already cached by Ollama |
| LLM warm, prompt cache cold (observed in an earlier repeat of the probe) | 11.8 s for the first request, then 1.4–1.9 s | The first request with a new prompt + tool schemas has to evaluate the full prompt on the CPU |
| Memory used by Ollama while `qwen2.5:1.5b` is loaded | **1109 MB** (0 MB VRAM) | From `/api/ps`; only one model is kept loaded (switching models unloads the previous one) |
| RAG indexing: 40 Markdown files, 124 KB → 160 chunks | **0.49 s** | SQLite FTS5, no embedding model loaded |
| RAG search (5 queries, top 4 each) | **1.7 ms median** (1.4–4.2 ms) | BM25 over FTS5; every query returned 4 hits |
| Process RSS after RAG load | 39.7 MB | +0.7 MB |
| Offline TTS (Windows SAPI, 45-character sentence) | **1.7 s** | Produces a 149 KB WAV file |
| Offline STT (`faster-whisper` `tiny.en`, CPU `int8`) | **4.9 s cold**, **1.1 s warm** | Cold includes loading the Whisper model; transcript of the SAPI audio matched the source sentence exactly |
| Process RSS with Whisper `tiny.en` loaded in-process | 129.1 MB | In the CLI/voice process; `ibi serve` uses the same in-process loader when voice mode is on |
| Embeddings (`nomic-embed-text`) | not measured | Model not pulled on this machine; the probe reports it as skipped |

## How to reproduce

```bash
# from the repository root, with Ollama running and qwen2.5:1.5b pulled
python benchmarks/perf_probe.py --speech --json benchmarks/last_run.json
```

Useful options: `--model llama3.2:3b`, `--num-ctx 4096`, `--runs 5`, `--docs 200`,
`--embeddings` (needs `ollama pull nomic-embed-text`), `--keep-home`.

The probe creates a temporary `IBI_HOME` and deletes it afterwards; it does not
touch your real conversations, documents or settings, and it unloads the
measured model before the cold run.

## What the probe does not measure

- GPU inference (IBI is configured for CPU-only machines; Ollama reports 0 MB VRAM here).
- The web UI itself (first paint, SSE latency). Interactive timings seen during
  the screenshot run on the same machine: router replies around 10–19 ms,
  `desktop_screenshot` about 1.6 s, and `qwen2.5:1.5b` answers with tool
  schemas in roughly 2–19 s depending on prompt-cache warmth and reply length.
- Linux desktop automation, the Tkinter widget and real microphone input:
  these were not available on the measurement machine (see the limitations in
  the README).
