#!/usr/bin/env python3
"""Measure IBI's real latency and memory footprint on the current machine.

Every measurement goes through IBI's own code (agent, router, RAG, speech) with a
throw-away IBI_HOME, so prompt building, routing, history handling and SQLite
work are all included. No numbers are hard-coded: run it on your own hardware.

    python benchmarks/perf_probe.py                 # router, LLM and RAG sections
    python benchmarks/perf_probe.py --speech        # also offline TTS -> STT round trip
    python benchmarks/perf_probe.py --model llama3.2:3b --num-ctx 2048 --runs 3
    python benchmarks/perf_probe.py --json benchmarks/last_run.json

The LLM section needs Ollama running with the model pulled; without it that
section is reported as skipped and the rest still runs offline.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ibi.paths import get_paths  # noqa: E402
from ibi.services import Services  # noqa: E402

LLM_PROMPT = "In one short sentence, what is a local-first assistant?"
ROUTER_PROMPT = "What time is it?"
SEARCH_QUERIES = [
    "water the tomatoes compost",
    "project budget travel receipt",
    "onboarding laptop mentor",
    "release test suite changelog",
    "local document search index",
]
TTS_SENTENCE = "The quick brown fox jumps over the lazy dog."


# --------------------------------------------------------------------------- helpers
def ms(seconds: float) -> float:
    return round(seconds * 1000.0, 1)


def median(values: list[float]) -> float | None:
    return round(statistics.median(values), 2) if values else None


def cpu_name() -> str:
    if sys.platform == "win32":
        try:
            out = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name",
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or "unknown"


def process_rss_mb() -> float | None:
    """Resident memory of this Python process (IBI's own footprint)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(ProcessMemoryCounters),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
                return round(counters.WorkingSetSize / (1024 * 1024), 1)
        except Exception:
            return None
        return None
    try:
        pages = int(Path("/proc/self/statm").read_text(encoding="utf-8").split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024), 1)
    except Exception:
        return None


def http_json(url: str, payload: dict[str, Any] | None = None, timeout: float = 10.0) -> Any:
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError(f"Only http(s) URLs are supported: {url}")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - scheme checked above
        return json.loads(response.read().decode("utf-8"))


def ollama_reachable(ollama_url: str) -> bool:
    try:
        return bool(http_json(f"{ollama_url}/api/version", timeout=3).get("version"))
    except Exception:
        return False


def ollama_loaded(ollama_url: str) -> list[dict[str, Any]]:
    """Models Ollama currently keeps in memory, as reported by /api/ps."""
    try:
        data = http_json(f"{ollama_url}/api/ps", timeout=5)
    except Exception:
        return []
    out = []
    for model in data.get("models") or []:
        out.append(
            {
                "name": model.get("name") or model.get("model"),
                "size_mb": round((model.get("size") or 0) / 1e6, 1),
                "vram_mb": round((model.get("size_vram") or 0) / 1e6, 1),
                "context": model.get("context_length"),
            }
        )
    return out


def unload_model(ollama_url: str, model: str) -> None:
    try:
        http_json(f"{ollama_url}/api/generate", {"model": model, "keep_alive": 0}, timeout=20)
    except Exception:
        return
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not any(m["name"] == model for m in ollama_loaded(ollama_url)):
            return
        time.sleep(0.3)


def _synthetic_docs(count: int) -> list[tuple[str, str]]:
    topics = [
        ("garden", "Water the tomatoes every second morning, prune the basil on Fridays and keep the compost covered."),
        ("budget", "The project budget is reviewed on the first Monday of each month; travel costs need a receipt."),
        ("onboarding", "New team members receive a laptop, a reading list and a mentor for the first two weeks."),
        ("release", "Before a release, run the full test suite, update the changelog and tag the version."),
    ]
    docs = []
    for index in range(count):
        topic, sentence = topics[index % len(topics)]
        paragraphs = [f"# Operations note {index:02d} ({topic})", ""]
        for line in range(12):
            paragraphs.append(
                f"Entry {line + 1}: {sentence} Reference code {topic}-{index:02d}-{line:02d} applies to "
                f"section {line % 5 + 1}. Keep this note with the other {topic} records so the local "
                f"document search index can find it later."
            )
            paragraphs.append("")
        docs.append((f"note-{index:02d}-{topic}.md", "\n".join(paragraphs)))
    return docs


def usage_tokens_per_sec(usage: dict[str, Any]) -> float | None:
    count = usage.get("eval_count")
    duration = usage.get("eval_duration")
    if count and duration:
        return round(float(count) / (float(duration) / 1e9), 1)
    return None


# --------------------------------------------------------------------------- sections
def run_router(services: Any, runs: int) -> dict[str, Any]:
    times: list[float] = []
    sample = ""
    for _ in range(runs):
        started = time.perf_counter()
        response = services.agent.handle(None, ROUTER_PROMPT)
        times.append(ms(time.perf_counter() - started))
        if not response.used_router:
            raise RuntimeError("The router did not answer the deterministic prompt; aborting the router benchmark.")
        sample = response.message.get("content", "")
    return {
        "prompt": ROUTER_PROMPT,
        "runs": runs,
        "times_ms": times,
        "median_ms": median(times),
        "min_ms": min(times),
        "max_ms": max(times),
        "sample_reply": sample[:120],
    }


def run_llm(services: Any, ollama_url: str, model: str, runs: int) -> dict[str, Any]:
    section: dict[str, Any] = {"model": model, "prompt": LLM_PROMPT}
    if not ollama_reachable(ollama_url):
        section["skipped"] = f"Ollama is not reachable at {ollama_url}"
        return section
    _provider, active_model = services.providers.active()
    unload_model(ollama_url, active_model)
    section["loaded_before_cold_run"] = ollama_loaded(ollama_url)

    started = time.perf_counter()
    response = services.agent.handle(None, LLM_PROMPT)
    cold_seconds = time.perf_counter() - started
    meta = response.message.get("meta") or {}
    cold_usage = meta.get("usage") or {}
    if meta.get("error"):
        section["skipped"] = f"Ollama request failed: {response.message.get('content', '')[:200]}"
        return section
    section["cold_seconds"] = round(cold_seconds, 2)
    section["cold_reply_seconds"] = round(response.duration_ms / 1000, 2)
    section["cold_load_seconds"] = round((cold_usage.get("load_duration") or 0) / 1e9, 2)
    section["cold_tokens"] = cold_usage.get("eval_count")
    section["cold_tokens_per_sec"] = usage_tokens_per_sec(cold_usage)
    section["loaded_after_cold_run"] = ollama_loaded(ollama_url)
    sample = response.message.get("content", "")

    warm: list[dict[str, Any]] = []
    for _ in range(runs):
        started = time.perf_counter()
        response = services.agent.handle(None, LLM_PROMPT)
        seconds = time.perf_counter() - started
        usage = ((response.message.get("meta") or {}).get("usage")) or {}
        warm.append(
            {
                "seconds": round(seconds, 2),
                "tokens": usage.get("eval_count"),
                "tokens_per_sec": usage_tokens_per_sec(usage),
            }
        )
        sample = response.message.get("content", "")
    section["warm_runs"] = warm
    section["warm_median_seconds"] = median([w["seconds"] for w in warm])
    section["warm_median_tokens_per_sec"] = median(
        [w["tokens_per_sec"] for w in warm if w["tokens_per_sec"] is not None]
    )
    section["sample_reply"] = sample[:240]
    return section


def run_rag(services: Any, docs_dir: Path, doc_count: int) -> dict[str, Any]:
    for name, text in _synthetic_docs(doc_count):
        (docs_dir / name).write_text(text, encoding="utf-8")
    total_bytes = sum(p.stat().st_size for p in docs_dir.glob("*.md"))
    started = time.perf_counter()
    indexed = services.rag.index_roots()
    index_seconds = time.perf_counter() - started
    stats = services.rag.stats()

    search_times: list[float] = []
    hit_counts: list[int] = []
    first_title = ""
    for query in SEARCH_QUERIES:
        started = time.perf_counter()
        hits = services.rag.search(query, k=4)
        search_times.append(ms(time.perf_counter() - started))
        hit_counts.append(len(hits))
        if hits and not first_title:
            first_title = str(hits[0].get("title") or hits[0].get("source") or "")
    return {
        "documents_created": doc_count,
        "source_bytes": total_bytes,
        "index_seconds": round(index_seconds, 3),
        "files_indexed": indexed.get("files_indexed"),
        "chunks_added": indexed.get("chunks_added"),
        "files_failed": indexed.get("files_failed"),
        "stats_after_index": stats,
        "search_queries": SEARCH_QUERIES,
        "search_times_ms": search_times,
        "search_median_ms": median(search_times),
        "hit_counts": hit_counts,
        "first_hit_title": first_title,
        "fts5_enabled": stats.get("fts"),
    }


def run_speech(services: Any, tmp_dir: Path) -> dict[str, Any]:
    section: dict[str, Any] = {}
    from ibi.speech.stt import STTError, WhisperSTT
    from ibi.speech.tts import TTSError, detect_backend, synthesize

    section["tts_backend"] = detect_backend(services.config)
    wav = tmp_dir / "bench-tts.wav"
    try:
        started = time.perf_counter()
        synthesize(TTS_SENTENCE, wav, services.config)
        section["tts_seconds"] = round(time.perf_counter() - started, 2)
        section["tts_wav_bytes"] = wav.stat().st_size
    except TTSError as exc:
        section["tts_error"] = str(exc)
        return section
    try:
        stt = WhisperSTT(services.config)
        started = time.perf_counter()
        first = stt.transcribe(wav)
        section["stt_cold_seconds"] = round(time.perf_counter() - started, 2)
        started = time.perf_counter()
        stt.transcribe(wav)
        section["stt_warm_seconds"] = round(time.perf_counter() - started, 2)
        section["stt_model"] = services.config.speech.stt_model
        section["stt_heard"] = first.get("text", "")
        section["stt_matches_source"] = (first.get("text", "").strip().lower().rstrip(".") == TTS_SENTENCE.lower().rstrip("."))
    except STTError as exc:
        section["stt_error"] = str(exc)
    return section


def run_embeddings(services: Any, ollama_url: str, model: str) -> dict[str, Any] | None:
    """Optional: how long an embedding model takes on this machine (only if it is already pulled)."""
    try:
        tags = http_json(f"{ollama_url}/api/tags", timeout=5)
    except Exception:
        return None
    names = {m.get("name") for m in tags.get("models") or []}
    embed_model = services.config.rag.embed_model
    if embed_model not in names:
        return {"skipped": f"embedding model '{embed_model}' is not pulled"}
    started = time.perf_counter()
    vectors = services.providers.embed(["local document search with embeddings"] * 8, embed_model)
    return {
        "model": embed_model,
        "texts": 8,
        "seconds": round(time.perf_counter() - started, 2),
        "dimensions": len(vectors[0]) if vectors else 0,
    }


# --------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure IBI latency and memory on this machine.")
    parser.add_argument("--ollama", default=os.environ.get("IBI_OLLAMA_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--model", default="qwen2.5:1.5b", help="Ollama model to measure (default: qwen2.5:1.5b)")
    parser.add_argument("--runs", type=int, default=3, help="number of warm LLM runs (default: 3)")
    parser.add_argument("--num-ctx", type=int, default=2048, help="context window for the LLM runs (default: 2048)")
    parser.add_argument("--num-predict", type=int, default=200, help="reply token limit (default: 200)")
    parser.add_argument("--docs", type=int, default=40, help="synthetic documents for the RAG section (default: 40)")
    parser.add_argument("--speech", action="store_true", help="also measure the offline TTS -> STT round trip")
    parser.add_argument("--embeddings", action="store_true", help="also measure embeddings if the embedding model is pulled")
    parser.add_argument("--json", dest="json_path", default="", help="also write the report to this file")
    parser.add_argument("--keep-home", action="store_true", help="keep the temporary IBI_HOME for inspection")
    args = parser.parse_args(argv)

    home = Path(tempfile.mkdtemp(prefix="ibi-bench-"))
    report: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "environment": {
            "platform": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpu": cpu_name(),
            "cpu_count": os.cpu_count(),
            "ibi_version": _ibi_version(),
            "ollama": _ollama_version(args.ollama),
            "num_ctx": args.num_ctx,
            "num_predict": args.num_predict,
        },
        "results": {},
    }
    results: dict[str, Any] = report["results"]
    services: Services | None = None
    try:
        (home / "config.json").write_text(
            json.dumps(
                {
                    "server": {"host": "127.0.0.1", "open_browser": False},
                    "providers": [{"name": "ollama", "type": "ollama", "base_url": args.ollama, "enabled": True}],
                    "model": {
                        "provider": "ollama",
                        "name": args.model,
                        "num_ctx": args.num_ctx,
                        "num_predict": args.num_predict,
                        "timeout_sec": 300,
                    },
                }
            ),
            encoding="utf-8",
        )
        paths = get_paths(home)
        paths.ensure()
        services = Services(paths)
        results["process_rss_after_import_mb"] = process_rss_mb()

        results["router"] = run_router(services, max(5, args.runs * 2))
        results["llm"] = run_llm(services, args.ollama, args.model, args.runs)
        results["ollama_loaded_while_llm_warm"] = ollama_loaded(args.ollama)
        results["process_rss_after_llm_mb"] = process_rss_mb()
        results["rag"] = run_rag(services, paths.docs_dir, max(4, args.docs))
        results["process_rss_after_rag_mb"] = process_rss_mb()
        if args.embeddings:
            results["embeddings"] = run_embeddings(services, args.ollama, args.model)
        if args.speech:
            results["speech"] = run_speech(services, paths.tmp_dir)
            results["process_rss_after_speech_mb"] = process_rss_mb()
    finally:
        if services is not None:
            try:
                services.db.close()
            except Exception:
                pass
        if not args.keep_home:
            shutil.rmtree(home, ignore_errors=True)
        else:
            report["home"] = str(home)

    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json_path:
        target = Path(args.json_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def _ibi_version() -> str:
    try:
        import ibi

        return ibi.__version__
    except Exception:
        return "unknown"


def _ollama_version(ollama_url: str) -> str:
    try:
        return str(http_json(f"{ollama_url}/api/version", timeout=3).get("version") or "")
    except Exception:
        return ""


if __name__ == "__main__":
    raise SystemExit(main())
