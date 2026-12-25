"""Command-line interface for IBI.

Usage: ``ibi <command> [options]``. Every command writes its own runtime files
under ``IBI_HOME`` (or ``--home``); API keys stay in ``<IBI_HOME>/.env``.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import socket
import sys
import webbrowser
from pathlib import Path
from typing import Any

from . import APP_NAME, APP_TAGLINE, __version__
from .config import ConfigError, load_config
from .logging_setup import setup_logging
from .paths import get_paths

PROG = "ibi"


# --------------------------------------------------------------------- helpers
def _apply_home(args: argparse.Namespace) -> None:
    home = getattr(args, "home", None)
    if home:
        os.environ["IBI_HOME"] = str(Path(home).expanduser().resolve())


def _bootstrap(args: argparse.Namespace, *, console_logs: bool = False) -> tuple[Any, Any]:
    """Create paths, configure logging and return (paths, Services)."""
    from .services import Services

    _apply_home(args)
    paths = get_paths()
    paths.ensure()
    setup_logging(paths.logs_dir, "DEBUG" if getattr(args, "verbose", False) else "INFO", console=console_logs)
    return paths, Services(paths)


def _fail(message: str, code: int = 1) -> int:
    print(f"error: {message}", file=sys.stderr)
    return code


def _human_size(num: Any) -> str:
    try:
        value = float(num)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return ""


def _print_approval_hint(task: dict[str, Any]) -> None:
    print()
    print(f"[approval required] Task {task.get('id')}: {task.get('description') or task.get('tool')}")
    print("Approve it in `ibi chat` (interactive) or in the web UI under Activity, then check the result there.")


# --------------------------------------------------------------------- serve
def cmd_serve(args: argparse.Namespace) -> int:
    from .web import WebApp, WebAppError

    paths, services = _bootstrap(args, console_logs=args.verbose)
    app = WebApp(services, host=args.host, port=args.port)
    services.start()
    try:
        app.bind()
    except WebAppError as exc:
        services.stop()
        return _fail(str(exc))
    url = app.url
    print(f"{APP_NAME} {__version__} — {APP_TAGLINE}")
    print(f"Web UI:  {url}")
    print(f"Data:    {paths.home}")
    print("Press Ctrl+C to stop.")
    if services.config.server.open_browser and not args.no_browser and not args.host:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        app.start(background=False)
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        app.stop()
        services.stop()
    return 0


# ----------------------------------------------------------------------- ask
def cmd_ask(args: argparse.Namespace) -> int:
    text = " ".join(args.text).strip()
    if not text:
        return _fail("Nothing to ask — pass a question as text.")
    _, services = _bootstrap(args)
    services.start()
    try:
        response = services.agent.handle(
            args.conversation,
            text,
            use_router=not args.no_router,
            use_rag=not args.no_rag,
        )
        if args.json:
            print(json.dumps(response.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(response.message.get("content", ""))
            if response.approval:
                _print_approval_hint(response.approval)
        return 0
    except ValueError as exc:
        return _fail(str(exc))
    finally:
        services.stop()


# ---------------------------------------------------------------------- chat
CHAT_HELP = """Commands:
  /new    start a new conversation
  /exit   quit
  /help   show this help
Anything else is sent to IBI. Tools that need approval prompt you with [y/N]."""


def cmd_chat(args: argparse.Namespace) -> int:
    _, services = _bootstrap(args)
    services.start()
    interactive = sys.stdin.isatty()
    cid = args.conversation
    if interactive:
        print(f"{APP_NAME} chat ({__version__}) — type /help for commands, /exit to quit.")
    try:
        while True:
            try:
                line = input("you> ") if interactive else sys.stdin.readline()
            except (EOFError, KeyboardInterrupt):
                if interactive:
                    print()
                break
            if not line:
                break
            text = line.strip()
            if not text:
                continue
            if text in ("/exit", "/quit"):
                break
            if text == "/help":
                print(CHAT_HELP)
                continue
            if text == "/new":
                cid = None
                print("Started a new conversation.")
                continue
            try:
                response = services.agent.handle(
                    cid,
                    text,
                    use_router=not args.no_router,
                    use_rag=not args.no_rag,
                )
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                continue
            cid = response.conversation_id
            print(f"ibi> {response.message.get('content', '')}")
            task = response.approval
            if task is not None:
                desc = task.get("description") or task.get("tool")
                answer = ""
                if interactive:
                    try:
                        answer = input(f"Approve `{desc}`? [y/N] ").strip().lower()
                    except (EOFError, KeyboardInterrupt):
                        print()
                        answer = ""
                if answer in ("y", "yes"):
                    try:
                        services.tasks.approve(task["id"])
                    except (KeyError, ValueError) as exc:
                        print(f"error: {exc}", file=sys.stderr)
                        continue
                    print("(running...)")
                    done = services.tasks.wait(task["id"], timeout=args.approval_timeout)
                    if done is None:
                        print("ibi> (still running — check Activity in the web UI for the result)")
                    elif done.get("status") == "done":
                        print(f"ibi> {done.get('result') or 'Done.'}")
                    else:
                        print(f"ibi> That failed: {done.get('error') or done.get('status')}")
                else:
                    try:
                        services.tasks.deny(task["id"], "Denied in terminal.")
                    except (KeyError, ValueError):
                        pass
                    print("ibi> Okay, I won't run it.")
        return 0
    finally:
        services.stop()


# -------------------------------------------------------------------- doctor
def _check(rows: list[dict[str, Any]], name: str, status: str, detail: str = "") -> None:
    rows.append({"name": name, "status": status, "detail": detail})


def cmd_doctor(args: argparse.Namespace) -> int:
    from .paths import resolve_home
    from .speech.stt import whisper_available
    from .speech.tts import detect_backend

    _apply_home(args)
    try:
        paths = get_paths()
        config = load_config(paths)
        paths.ensure()
    except ConfigError as exc:
        print(f"fail  config: {exc}", file=sys.stderr)
        return 1

    rows: list[dict[str, Any]] = []
    _check(rows, "version", "ok", f"{APP_NAME} {__version__} ({APP_TAGLINE})")
    py_ok = sys.version_info >= (3, 10)
    _check(rows, "python", "ok" if py_ok else "fail", f"{platform.python_version()} on {platform.system()} {platform.release()}")
    _check(rows, "ibi home", "ok", str(resolve_home()))
    cfg_state = "config.json found" if paths.config_file.exists() else "defaults (no config.json yet)"
    _check(rows, "config", "ok", cfg_state)
    writable = os.access(paths.home, os.W_OK)
    _check(rows, "data dir writable", "ok" if writable else "fail", str(paths.home))

    # Providers / model reachability (network call with short cache).
    try:
        from .services import Services

        services = Services(paths, config)
        listing = services.providers.list_models(force=True)
        for info in listing.get("providers", []):
            status = "ok" if info.get("available") else "warn"
            detail = f"{info.get('type')} @ {info.get('endpoint')} — {info.get('detail') or 'reachable'}"
            if info.get("blocked_by_privacy"):
                detail += " (blocked by privacy.local_only)"
            if info.get("error"):
                detail += f" — {info.get('error')}"
            _check(rows, f"provider {info.get('name')}", status, detail)
        status_info = services.providers.status()
        if status_info.get("llm_available"):
            _check(rows, "model", "ok", f"{status_info['provider']}/{status_info['model']} ready")
        else:
            _check(
                rows,
                "model",
                "warn",
                f"{status_info['provider']}/{status_info['model']} not ready: {status_info.get('detail')}. "
                "Start Ollama and run `ollama pull <model>` (e.g. qwen2.5:1.5b).",
            )
        stats = services.rag.stats()
        _check(rows, "rag index", "ok", f"{stats.get('documents', 0)} documents, {stats.get('chunks', 0)} chunks")
        try:
            discovered = services.plugins.discover()
            loaded = [p["name"] for p in discovered if p.get("loaded")]
            _check(rows, "plugins", "ok", f"{len(discovered)} found, {len(loaded)} loaded")
        except Exception as exc:
            _check(rows, "plugins", "warn", str(exc))
        _check(rows, "mcp servers", "ok", f"{len([c for c in config.mcp_servers if c.name])} configured")
        services.db.close()
    except Exception as exc:
        _check(rows, "services", "fail", f"{exc.__class__.__name__}: {exc}")

    # Optional capabilities.
    tts = detect_backend(config)
    _check(
        rows,
        "tts",
        "ok" if tts else "warn",
        f"backend: {tts}" if tts else "no offline TTS backend found (Windows SAPI / piper / espeak-ng)",
    )
    stt_ok, stt_detail = whisper_available()
    if stt_ok:
        _check(rows, "stt", "ok", f"faster-whisper {stt_detail} (model: {config.speech.stt_model})")
    else:
        _check(rows, "stt", "warn", f"faster-whisper {stt_detail}")
    for module, label, hint in (
        ("playwright", "browser automation", 'pip install "ibi-assistant[browser]" and run: playwright install chromium'),
        ("pypdf", "PDF documents", 'pip install "ibi-assistant[docs]"'),
        ("tkinter", "desktop widget", "install Tk for your Python (python3-tk on Linux)"),
    ):
        present = importlib.util.find_spec(module) is not None
        _check(rows, label, "ok" if present else "warn", "available" if present else f"not installed — {hint}")

    # Port availability for the web UI.
    host = config.server.host or "127.0.0.1"
    any_host = host in ("0.0.0.0", "::", "")  # nosec B104  # noqa: S104 - comparison, not a bind
    probe_host = "127.0.0.1" if any_host else host
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((probe_host.strip("[]"), int(config.server.port)))
        _check(rows, "web port", "ok", f"{host}:{config.server.port} is free")
    except OSError:
        _check(rows, "web port", "warn", f"{host}:{config.server.port} is already in use (is IBI already running?)")
    finally:
        sock.close()

    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        width = max(len(r["name"]) for r in rows)
        for row in rows:
            print(f"{row['status']:<4}  {row['name']:<{width}}  {row['detail']}")
        fails = sum(1 for r in rows if r["status"] == "fail")
        warns = sum(1 for r in rows if r["status"] == "warn")
        print(f"\n{fails} failed, {warns} warning(s).")
    return 1 if any(r["status"] == "fail" for r in rows) else 0


# --------------------------------------------------------------------- index
def _summarize_index(result: dict[str, Any]) -> str:
    parts = [
        f"{result.get('files_indexed', 0)} indexed",
        f"{result.get('chunks_added', 0)} chunks",
    ]
    if result.get("files_removed"):
        parts.append(f"{result['files_removed']} removed")
    if result.get("files_skipped"):
        parts.append(f"{result['files_skipped']} skipped")
    if result.get("files_failed"):
        parts.append(f"{result['files_failed']} failed")
    return ", ".join(parts)


def cmd_index(args: argparse.Namespace) -> int:
    _, services = _bootstrap(args)
    try:
        targets = args.paths or []
        if not targets:
            result = services.rag.index_roots()
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                roots = ", ".join(result.get("roots", []))
                print(f"Indexed configured roots ({roots}): {_summarize_index(result)}")
        else:
            for target in targets:
                result = services.rag.index_path(target, recursive=not args.no_recursive, allow_outside=True)
                if args.json:
                    print(json.dumps(result, indent=2))
                else:
                    print(f"{target}: {_summarize_index(result)}")
        stats = services.rag.stats()
        if not args.json:
            print(f"Total: {stats.get('documents', 0)} documents, {stats.get('chunks', 0)} chunks.")
        return 0
    except Exception as exc:
        return _fail(str(exc))
    finally:
        services.db.close()


# -------------------------------------------------------------------- search
def cmd_search(args: argparse.Namespace) -> int:
    _, services = _bootstrap(args)
    try:
        hits = services.rag.search(args.query, k=args.limit or None)
        if args.json:
            print(json.dumps(hits, indent=2, ensure_ascii=False))
            return 0
        if not hits:
            print("No matching documents. Index files first with `ibi index <path>`.")
            return 0
        for i, hit in enumerate(hits, 1):
            where = hit.get("source", "")
            if hit.get("heading"):
                where += f" § {hit['heading']}"
            print(f"[{i}] {hit.get('title') or where}  ({where})  score={hit.get('score')}")
            print(f"    {' '.join((hit.get('snippet') or hit.get('content') or '').split())}")
            print()
        return 0
    except Exception as exc:
        return _fail(str(exc))
    finally:
        services.db.close()


# -------------------------------------------------------------------- models
def cmd_models(args: argparse.Namespace) -> int:
    action = args.models_action or "list"
    paths, services = _bootstrap(args)
    try:
        if action == "list":
            data = services.providers.list_models(force=True)
            if getattr(args, "json", False):
                print(json.dumps(data, indent=2))
                return 0
            selected = data.get("selected", {})
            models = data.get("models", [])
            if not models:
                print("No models available. Is Ollama running? Try: ollama pull qwen2.5:1.5b")
            for m in models:
                star = "*" if (m["name"] == selected.get("model") and m["provider"] == selected.get("provider")) else " "
                extras = [
                    part
                    for part in (
                        m.get("parameter_size") or "",
                        m.get("quantization") or "",
                        _human_size(m.get("size")),
                        "loaded" if m.get("loaded") else "",
                        m.get("label") or "",
                    )
                    if part
                ]
                print(f"{star} {m['provider']}/{m['name']}  {' · '.join(extras)}")
            for info in data.get("providers", []):
                if not info.get("available"):
                    print(f"! provider {info.get('name')}: {info.get('detail') or 'unavailable'}")
            return 0
        if action == "use":
            model = args.model
            provider_name = args.provider
            if not provider_name:
                listing = services.providers.list_models(force=True)
                match = next((m for m in listing.get("models", []) if m["name"] == model), None)
                if match is None:
                    return _fail(f"Model '{model}' was not found on any provider. Run `ibi models` to list available models.")
                provider_name = match["provider"]
            try:
                chosen = services.providers.set_selection(provider_name, model)
            except ValueError as exc:
                return _fail(str(exc))
            services.config.save(paths=paths)
            print(f"Selected {chosen['provider']}/{chosen['model']}.")
            return 0
        if action == "unload":
            from .providers import ProviderError

            unloaded: list[str] = []
            errors: list[str] = []
            for provider in services.providers.providers():
                if getattr(provider, "type_name", "") != "ollama":
                    continue
                try:
                    loaded_now = list(provider.loaded_models())
                except ProviderError as exc:
                    errors.append(f"{provider.name}: {exc}")
                    continue
                for loaded in loaded_now:
                    try:
                        provider.unload(loaded)
                        unloaded.append(loaded)
                    except ProviderError as exc:
                        errors.append(f"{provider.name}/{loaded}: {exc}")
            if unloaded:
                print("Unloaded: " + ", ".join(unloaded))
            else:
                print("No models were loaded.")
            for err in errors:
                print(f"! {err}", file=sys.stderr)
            return 1 if errors and not unloaded else 0
        return _fail(f"Unknown models action: {action}")
    finally:
        services.db.close()


# ----------------------------------------------------------------------- mcp
def cmd_mcp(args: argparse.Namespace) -> int:
    action = args.mcp_action or "list"
    _apply_home(args)
    paths = get_paths()
    paths.ensure()
    if action == "serve":
        from .mcp.server import MCPServer
        from .services import Services

        setup_logging(paths.logs_dir, "DEBUG" if args.verbose else "INFO", console=False)
        services = Services(paths)
        try:
            return MCPServer(services).serve(stdin=sys.stdin, stdout=sys.stdout)
        finally:
            services.db.close()
    if action == "list":
        _, services = _bootstrap(args)
        try:
            services.mcp.start()
            rows = services.mcp.status()
            if getattr(args, "json", False):
                print(json.dumps(rows, indent=2))
                return 0
            if not rows:
                print("No MCP servers configured. Add them under Settings → MCP servers.")
            for row in rows:
                state = "disabled" if not row.get("enabled") else ("connected" if row.get("connected") else "not connected")
                line = f"{row['name']}: {state}, {row.get('tools', 0)} tool(s)"
                if row.get("error"):
                    line += f" — {row['error']}"
                print(line)
            return 0
        finally:
            services.mcp.stop(publish=False)
            services.db.close()
    return _fail(f"Unknown mcp action: {action}")


# -------------------------------------------------------------------- widget
def cmd_widget(args: argparse.Namespace) -> int:
    try:
        from .widget import run_widget
    except ImportError as exc:
        return _fail(f"Tkinter is not available in this Python: {exc}")
    _apply_home(args)
    paths = get_paths()
    paths.ensure()
    setup_logging(paths.logs_dir, "DEBUG" if args.verbose else "INFO", console=False)
    return run_widget(paths=paths, conversation_id=args.conversation)


# ------------------------------------------------------------------- transcribe
def cmd_transcribe(args: argparse.Namespace) -> int:
    from .speech.stt import STTError

    audio = Path(args.file).expanduser()
    if not audio.is_file():
        return _fail(f"Audio file not found: {audio}")
    _, services = _bootstrap(args)
    try:
        result = services.stt.transcribe(audio, language=args.language or services.config.speech.stt_language or None)
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(result.get("text", ""))
        return 0
    except STTError as exc:
        return _fail(str(exc))
    finally:
        services.db.close()


# ----------------------------------------------------------------------- speak
def cmd_speak(args: argparse.Namespace) -> int:
    from .speech.tts import TTSError, play_audio, synthesize, synthesize_bytes

    text = " ".join(args.text).strip()
    if not text:
        return _fail("Nothing to speak — pass text.")
    _apply_home(args)
    paths = get_paths()
    paths.ensure()
    try:
        config = load_config(paths)
        if args.out:
            out = synthesize(text, args.out, config)
            print(str(out))
            return 0
        data = synthesize_bytes(text, config)
        tmp = paths.tmp_dir / "ibi-speak.wav"
        tmp.write_bytes(data)
        if play_audio(tmp):
            return 0
        print(f"Could not play audio on this system; the WAV file was kept at {tmp}", file=sys.stderr)
        return 1
    except TTSError as exc:
        return _fail(str(exc))


# ----------------------------------------------------------------------- voice
def cmd_voice(args: argparse.Namespace) -> int:
    import threading

    from .speech.stt import STTError, whisper_available
    from .speech.tts import TTSError
    from .speech.wake import VoiceError, VoiceLoop

    _, services = _bootstrap(args)
    try:
        if importlib.util.find_spec("sounddevice") is None:
            return _fail(
                'Microphone capture needs sounddevice: pip install "ibi-assistant[speech]" (or use the mic button in the web UI).'
            )
        ok, detail = whisper_available()
        if not ok:
            return _fail(f"Offline speech recognition is not available: {detail}")
        loop = VoiceLoop(services, logger=services.log.getChild("voice"))
        loop.conversation_id = args.conversation
        stop = threading.Event()
        mode = "say a wake word, then your request" if not args.no_wake else "just speak your request"
        print(f"{APP_NAME} voice ({__version__}) — {mode}. Press Ctrl+C to stop.", flush=True)
        services.start()
        try:
            loop.run_forever(
                stop,
                wake_only=not args.no_wake,
                speak=not args.silent,
                echo=True,
                once=args.once,
            )
        except KeyboardInterrupt:
            stop.set()
        return 0
    except (VoiceError, STTError, TTSError) as exc:
        return _fail(str(exc))
    finally:
        services.stop()


# -------------------------------------------------------------------- plugins
def cmd_plugins(args: argparse.Namespace) -> int:
    action = args.plugins_action or "list"
    paths, services = _bootstrap(args)
    try:
        manager = services.plugins
        if action == "list":
            rows = manager.discover()
            if getattr(args, "json", False):
                print(json.dumps({"plugins": rows, "dirs": [str(d) for d in manager.search_dirs()]}, indent=2))
                return 0
            if not rows:
                print("No plugins found. Drop a plugin folder into: " + ", ".join(str(d) for d in manager.search_dirs()))
            for row in rows:
                if row.get("loaded"):
                    state = "loaded"
                elif row.get("error"):
                    state = "broken"
                elif row.get("enabled"):
                    state = "enabled"  # remembered for the next start; this short-lived command does not import it
                else:
                    state = "available"
                extra = f" — {row['error']}" if row.get("error") else (f" — {row.get('description')}" if row.get("description") else "")
                print(f"{row['name']} {row.get('version') or ''} [{state}]{extra}")
            return 0
        if action in ("load", "unload"):
            name = args.name
            enabled = set(services.config.plugins.enabled)
            try:
                if action == "load":
                    manager.load(name)
                    enabled.add(name)
                else:
                    # `ibi plugins load` exits after importing the plugin, so a plugin enabled earlier is not
                    # loaded in this fresh process yet; disabling it must still work.
                    was_loaded = manager.unload(name)
                    if not was_loaded and name not in enabled:
                        return _fail(f"Plugin '{name}' was not loaded.")
                    enabled.discard(name)
            except Exception as exc:
                return _fail(str(exc))
            services.config.plugins.enabled = sorted(enabled)
            services.config.save(paths=paths)
            print(f"{name}: {action}ed." if action == "load" else f"{name}: unloaded.")
            return 0
        return _fail(f"Unknown plugins action: {action}")
    finally:
        services.db.close()


# --------------------------------------------------------------------- version
def cmd_version(args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps({"app": APP_NAME, "version": __version__, "python": platform.python_version()}))
    else:
        print(f"{APP_NAME} {__version__} — {APP_TAGLINE}")
    return 0


# ---------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=f"{APP_NAME} — {APP_TAGLINE}. Local-first AI assistant for modest hardware.",
        epilog="Run `ibi <command> --help` for details on a command.",
    )
    parser.add_argument("--home", metavar="DIR", help="override IBI_HOME (config, database, documents, plugins)")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument("--verbose", action="store_true", help="also print debug logs to the console where supported")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p = sub.add_parser("serve", help="start the local web UI and assistant service")
    p.add_argument("--host", help="bind address (default: config server.host, usually 127.0.0.1)")
    p.add_argument("--port", type=int, help="port to listen on (default: config server.port, usually 8765)")
    p.add_argument("--no-browser", action="store_true", help="do not open the browser on start")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("ask", help="ask one question and print the answer")
    p.add_argument("text", nargs="+", help="the question or instruction")
    p.add_argument("--conversation", metavar="ID", help="continue an existing conversation")
    p.add_argument("--no-router", action="store_true", help="skip the deterministic fast path")
    p.add_argument("--no-rag", action="store_true", help="do not attach matching documents")
    p.add_argument("--json", action="store_true", help="print the full response as JSON")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("chat", help="interactive terminal chat with inline approval prompts")
    p.add_argument("--conversation", metavar="ID", help="continue an existing conversation")
    p.add_argument("--no-router", action="store_true", help="skip the deterministic fast path")
    p.add_argument("--no-rag", action="store_true", help="do not attach matching documents")
    p.add_argument("--approval-timeout", type=float, default=120.0, help="seconds to wait for an approved task")
    p.set_defaults(func=cmd_chat)

    p = sub.add_parser("doctor", help="check environment, model, speech, browser and optional extras")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("index", help="index documents for local search / RAG")
    p.add_argument("paths", nargs="*", help="files or folders to index (default: configured rag.roots)")
    p.add_argument("--no-recursive", action="store_true", help="do not descend into subfolders")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("search", help="search indexed documents")
    p.add_argument("query", nargs="+", help="search query")
    p.add_argument("-k", "--limit", type=int, default=0, help="number of results (default: config rag.top_k)")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p.set_defaults(func=lambda a: cmd_search(_join_query(a)))

    p = sub.add_parser("models", help="list, select or unload models")
    msub = p.add_subparsers(dest="models_action", metavar="<action>")
    ml = msub.add_parser("list", help="list available models (default)")
    ml.add_argument("--json", action="store_true")
    mu = msub.add_parser("use", help="select the model to use")
    mu.add_argument("model", help="model name, e.g. qwen2.5:1.5b")
    mu.add_argument("--provider", help="provider name (default: first provider offering the model)")
    msub.add_parser("unload", help="unload all Ollama models from memory")
    p.set_defaults(func=cmd_models, models_action=None)

    p = sub.add_parser("mcp", help="MCP: serve IBI's tools over stdio, or list configured MCP servers")
    msub = p.add_subparsers(dest="mcp_action", metavar="<action>")
    msub.add_parser("serve", help="run the stdio MCP server (JSON-RPC on stdin/stdout)")
    mlist = msub.add_parser("list", help="list configured MCP servers and their tools")
    mlist.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_mcp, mcp_action=None)

    p = sub.add_parser("widget", help="launch the floating desktop widget (Tkinter)")
    p.add_argument("--conversation", metavar="ID", help="conversation to open")
    p.set_defaults(func=cmd_widget)

    p = sub.add_parser("transcribe", help="transcribe an audio file offline (faster-whisper)")
    p.add_argument("file", help="audio file (wav, mp3, m4a, ogg, webm …)")
    p.add_argument("--language", help="language code (default: config speech.stt_language)")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p.set_defaults(func=cmd_transcribe)

    p = sub.add_parser("speak", help="synthesize speech offline (plays it, or writes a WAV with --out)")
    p.add_argument("text", nargs="+", help="text to speak")
    p.add_argument("-o", "--out", metavar="FILE.wav", help="write the WAV to a file instead of playing it")
    p.set_defaults(func=cmd_speak)

    p = sub.add_parser("voice", help="hands-free voice mode: wake word, offline speech recognition and spoken replies")
    p.add_argument("--conversation", metavar="ID", help="continue an existing conversation")
    p.add_argument("--no-wake", action="store_true", help="skip the wake word and treat every utterance as a command")
    p.add_argument("--silent", action="store_true", help="print replies instead of speaking them")
    p.add_argument("--once", action="store_true", help="handle one utterance and exit (push-to-talk)")
    p.set_defaults(func=cmd_voice)

    p = sub.add_parser("plugins", help="list, load or unload plugins")
    psub = p.add_subparsers(dest="plugins_action", metavar="<action>")
    pl = psub.add_parser("list", help="list discovered plugins (default)")
    pl.add_argument("--json", action="store_true")
    pload = psub.add_parser("load", help="load a plugin and remember it as enabled")
    pload.add_argument("name")
    punload = psub.add_parser("unload", help="unload a plugin and disable it")
    punload.add_argument("name")
    p.set_defaults(func=cmd_plugins, plugins_action=None)

    p = sub.add_parser("version", help="print version information")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_version)
    return parser


def _join_query(args: argparse.Namespace) -> argparse.Namespace:
    args.query = " ".join(args.query)
    return args


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 0
    try:
        return int(func(args) or 0)
    except ConfigError as exc:
        return _fail(f"Configuration error: {exc}")
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
