"""Command-line interface: every subcommand against an isolated IBI home and fake Ollama."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from ibi import __version__
from ibi.cli import main
from ibi.config import load_config
from ibi.paths import get_paths
from ibi.speech.stt import whisper_available
from ibi.speech.tts import detect_backend

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_NOTES = REPO_ROOT / "examples" / "plugins" / "notes"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def write_config(home: Path, *, base_url: str, **extra) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    cfg: dict = {
        "server": {"open_browser": False, "port": free_port()},
        "providers": [{"name": "ollama", "type": "ollama", "base_url": base_url}],
    }
    cfg.update(extra)
    target = home / "config.json"
    target.write_text(json.dumps(cfg), encoding="utf-8")
    return target


def cli(capsys, home: Path, *argv: str) -> tuple[int, str, str]:
    code = main(["--home", str(home), *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# --------------------------------------------------------------------------
# general
# --------------------------------------------------------------------------
def test_version_and_help(capsys, tmp_path):
    home = tmp_path / "cli-home"
    code, out, err = cli(capsys, home, "version")
    assert code == 0 and out.strip() == f"IBI {__version__} — Intelligent Personal Assistant"
    assert err == ""

    code, out, _ = cli(capsys, home, "version", "--json")
    data = json.loads(out)
    assert data == {"app": "IBI", "version": __version__, "python": sys.version.split()[0]}

    code, out, _ = cli(capsys, home)  # no command prints help
    assert code == 0 and "usage: ibi" in out and "ask" in out and "serve" in out

    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0


def test_broken_config_is_reported_as_a_clean_error(capsys, tmp_path):
    home = tmp_path / "cli-home"
    home.mkdir(parents=True)
    (home / "config.json").write_text("{not json", encoding="utf-8")

    code, out, err = cli(capsys, home, "ask", "hello")
    assert code == 1 and out == ""
    assert err.startswith("error: Configuration error:") and "Could not read" in err

    code, out, err = cli(capsys, home, "doctor")
    assert code == 1 and out == ""
    assert err.startswith("fail  config:")


# --------------------------------------------------------------------------
# ask / chat
# --------------------------------------------------------------------------
def test_ask_router_fast_path_plain_and_json(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)

    code, out, err = cli(capsys, home, "ask", "what", "time", "is", "it?")
    assert code == 0 and out.strip().startswith("It's ")
    assert "[approval required]" not in out
    assert fake_ollama.requests == []  # the router answered without loading a model

    code, out, err = cli(capsys, home, "ask", "what time is it?", "--json")
    assert code == 0
    data = json.loads(out)
    assert data["used_router"] is True and data["used_tools"] == ["time_now"]
    assert data["provider"] == "router" and data["model"] == ""
    assert data["message"]["content"].startswith("It's ")
    assert data["conversation_id"] and data["approval"] is None

    # Reminders go through the same path and are stored in the home's database.
    code, out, _ = cli(capsys, home, "ask", "remind", "me", "to", "call", "mom", "--json")
    assert code == 0
    added = json.loads(out)
    assert added["used_router"] is True and added["used_tools"] == ["reminders_add"]
    assert "call mom" in added["message"]["content"] and "Reminder #" in added["message"]["content"]

    code, out, _ = cli(capsys, home, "ask", "show my reminders", "--json")
    listed = json.loads(out)
    assert "call mom" in listed["message"]["content"]
    assert fake_ollama.requests == []


def test_ask_llm_path_with_fake_ollama(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url, rag={"auto_context": False})

    code, out, _ = cli(capsys, home, "ask", "--no-router", "tell", "me", "a", "joke")
    assert code == 0
    assert out.strip() == "echo: tell me a joke"
    chats = [r for r in fake_ollama.requests if r["path"] == "/api/chat"]
    assert len(chats) == 1 and chats[0]["payload"]["model"] == "qwen2.5:1.5b"
    assert chats[0]["payload"]["messages"][-1] == {"role": "user", "content": "tell me a joke"}

    # --json exposes the full response envelope and --conversation continues the same thread.
    code, out, _ = cli(capsys, home, "ask", "--no-router", "second", "question", "--json")
    first = json.loads(out)
    assert first["message"]["content"] == "echo: second question"
    assert first["used_router"] is False and first["provider"] == "ollama" and first["model"] == "qwen2.5:1.5b"
    assert first["duration_ms"] >= 0

    code, out, _ = cli(capsys, home, "ask", "--no-router", "--conversation", first["conversation_id"], "follow", "up", "--json")
    second = json.loads(out)
    assert second["conversation_id"] == first["conversation_id"]
    chats = [r for r in fake_ollama.requests if r["path"] == "/api/chat"]
    last_messages = chats[-1]["payload"]["messages"]
    assert [m["content"] for m in last_messages if m["role"] == "user"][-1] == "follow up"
    assert any("second question" in str(m.get("content", "")) for m in last_messages if m["role"] == "assistant")


def test_ask_validation_and_approval_hint(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)

    code, out, err = cli(capsys, home, "ask", "   ")
    assert code == 1 and out == "" and "Nothing to ask" in err

    code, out, err = cli(capsys, home, "ask", "x" * 20_001)
    assert code == 1 and "too long" in err

    # A router-matched action that needs approval is queued as a task and explained.
    code, out, err = cli(capsys, home, "ask", "take", "a", "screenshot")
    assert code == 0
    assert "Approval needed" in out and "[approval required] Task " in out
    assert "Approve it in `ibi chat`" in out
    assert fake_ollama.requests == []


def test_chat_non_interactive_commands_and_auto_deny(capsys, tmp_path, fake_ollama, monkeypatch):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)
    script = "\n".join(
        [
            "what time is it?",
            "/help",
            "take a screenshot",
            "/new",
            "/exit",
            "never reached",
        ]
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(script + "\n"))
    code, out, err = cli(capsys, home, "chat")
    assert code == 0
    lines = [line for line in out.splitlines() if line.strip()]
    assert lines[0].startswith("ibi> It's ")
    assert any(line.startswith("Commands:") for line in lines) and any("/new" in line for line in lines)
    assert any("Approval needed" in line for line in lines)
    assert "ibi> Okay, I won't run it." in lines
    assert "Started a new conversation." in lines
    assert "never reached" not in out and "echo:" not in out
    assert err == ""
    assert [r for r in fake_ollama.requests if r["path"] == "/api/chat"] == []


def test_chat_non_interactive_llm_reply_and_eof(capsys, tmp_path, fake_ollama, monkeypatch):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url, rag={"auto_context": False})
    monkeypatch.setattr(sys, "stdin", io.StringIO("tell me a poem\n"))
    code, out, err = cli(capsys, home, "chat", "--no-router")
    assert code == 0 and out.strip() == "ibi> echo: tell me a poem" and err == ""

    # Empty stdin exits cleanly without calling the model.
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    fake_ollama.requests.clear()
    code, out, err = cli(capsys, home, "chat")
    assert code == 0 and out == "" and fake_ollama.requests == []


# --------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------
def test_doctor_reports_all_subsystems(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)

    code, out, err = cli(capsys, home, "doctor", "--json")
    assert code == 0, out + err
    rows = json.loads(out)
    assert all(set(r) == {"name", "status", "detail"} for r in rows)
    assert all(r["status"] in ("ok", "warn", "fail") for r in rows)
    assert not [r for r in rows if r["status"] == "fail"]
    by_name = {r["name"]: r for r in rows}
    for expected in (
        "version",
        "python",
        "ibi home",
        "config",
        "data dir writable",
        "provider ollama",
        "model",
        "rag index",
        "plugins",
        "mcp servers",
        "tts",
        "stt",
        "browser automation",
        "PDF documents",
        "desktop widget",
        "web port",
    ):
        assert expected in by_name, expected
    assert by_name["ibi home"]["detail"] == str(home.resolve())
    assert by_name["config"]["detail"] == "config.json found"
    assert by_name["provider ollama"]["status"] == "ok"
    assert "Ollama 0.0.0-fake" in by_name["provider ollama"]["detail"]
    assert by_name["model"]["status"] == "ok" and "ollama/qwen2.5:1.5b ready" in by_name["model"]["detail"]
    # Optional extras report "ok" when installed and "warn" with an install hint when not,
    # so this test gives the same verdict whether or not speech/browser/docs are present.
    stt_ok, stt_detail = whisper_available()
    assert by_name["stt"]["status"] == ("ok" if stt_ok else "warn")
    assert "faster-whisper" in by_name["stt"]["detail"] and stt_detail in by_name["stt"]["detail"]
    assert by_name["web port"]["status"] == "ok"
    for label, module, hint in (
        ("browser automation", "playwright", 'pip install "ibi-assistant[browser]"'),
        ("PDF documents", "pypdf", 'pip install "ibi-assistant[docs]"'),
        ("desktop widget", "tkinter", "python3-tk"),
    ):
        if importlib.util.find_spec(module) is not None:
            assert by_name[label]["status"] == "ok", label
            assert by_name[label]["detail"] == "available"
        else:
            assert by_name[label]["status"] == "warn", label
            assert hint in by_name[label]["detail"]

    code, out, err = cli(capsys, home, "doctor")
    assert code == 0
    assert f"IBI {__version__}" in out and "0 failed" in out
    assert out.splitlines()[0].startswith("ok    version")


def test_doctor_warns_when_model_server_is_unreachable(capsys, tmp_path):
    home = tmp_path / "cli-home"
    write_config(home, base_url=f"http://127.0.0.1:{free_port()}")

    code, out, _ = cli(capsys, home, "doctor", "--json")
    assert code == 0  # unreachable model server is a warning, not a failure
    by_name = {r["name"]: r for r in json.loads(out)}
    assert by_name["provider ollama"]["status"] == "warn"
    assert by_name["model"]["status"] == "warn"
    assert "Start Ollama and run `ollama pull <model>`" in by_name["model"]["detail"]
    assert by_name["config"]["detail"] == "config.json found"


# --------------------------------------------------------------------------
# index / search
# --------------------------------------------------------------------------
def test_index_and_search(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)
    docs = home / "documents"
    docs.mkdir(parents=True)
    (docs / "guide.md").write_text(
        "# Solar Guide\n\nInstalling solar panels requires a south-facing roof and planning permission.\n",
        encoding="utf-8",
    )
    (docs / "recipes.txt").write_text("Banana bread: mash three ripe bananas and bake for fifty minutes.\n", encoding="utf-8")

    code, out, err = cli(capsys, home, "search", "banana")
    assert code == 0 and "No matching documents. Index files first with `ibi index <path>`." in out

    code, out, err = cli(capsys, home, "index")
    assert code == 0, err
    assert "Indexed configured roots" in out and str(docs) in out
    assert "2 indexed" in out and "2 documents" in out

    code, out, err = cli(capsys, home, "index")  # re-indexing is incremental, not duplicating
    assert code == 0 and "0 indexed" in out and "2 documents" in out

    code, out, err = cli(capsys, home, "search", "banana", "bread")
    assert code == 0 and "[1]" in out and "recipes.txt" in out and "three ripe bananas" in out
    assert "Solar Guide" not in out

    code, out, err = cli(capsys, home, "search", "solar", "--limit", "1", "--json")
    hits = json.loads(out)
    assert len(hits) == 1 and hits[0]["title"] and "solar" in (hits[0]["content"] or hits[0]["snippet"]).lower()

    code, out, err = cli(capsys, home, "search", "zzzzzz")
    assert code == 0 and "No matching documents." in out

    # Indexing an explicit target outside the configured roots is allowed from the CLI.
    outside = tmp_path / "notes-outside"
    outside.mkdir()
    (outside / "deep").mkdir()
    (outside / "outside.md").write_text("# Outside\n\nKumquats grow on small evergreen trees.\n", encoding="utf-8")
    (outside / "deep" / "nested.md").write_text("# Nested\n\nKumquat marmalade is tart.\n", encoding="utf-8")

    code, out, err = cli(capsys, home, "index", str(outside), "--no-recursive", "--json")
    assert code == 0, err
    result = json.loads(out)
    assert result["files_indexed"] == 1
    code, out, err = cli(capsys, home, "index", "--json", str(outside))
    assert code == 0 and json.loads(out)["files_indexed"] == 1  # only the nested file is new

    code, out, err = cli(capsys, home, "search", "kumquat", "--json")
    assert code == 0 and len(json.loads(out)) == 2

    code, out, err = cli(capsys, home, "index", str(tmp_path / "does-not-exist"))
    assert code == 1 and out == "" and err.startswith("error: ")

    code, out, err = cli(capsys, home, "index", "--json")
    assert code == 0 and json.loads(out)["files_indexed"] == 0


# --------------------------------------------------------------------------
# models
# --------------------------------------------------------------------------
def test_models_list_use_and_unload(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    cfg_path = write_config(home, base_url=fake_ollama.url)

    code, out, err = cli(capsys, home, "models")
    assert code == 0, err
    assert "* ollama/qwen2.5:1.5b" in out and "1.5B" in out and "Q4_K_M" in out and "loaded" in out
    assert "  ollama/qwen2.5:0.5b" in out and "! provider" not in out

    code, out, err = cli(capsys, home, "models", "list", "--json")
    data = json.loads(out)
    assert data["providers"][0]["name"] == "ollama" and data["providers"][0]["available"] is True
    assert {m["name"] for m in data["models"]} == {"qwen2.5:0.5b", "qwen2.5:1.5b", "llama3.2:1b"}
    assert data["selected"] == {"provider": "ollama", "model": "qwen2.5:1.5b"}

    code, out, err = cli(capsys, home, "models", "use", "llama3.2:1b")
    assert code == 0 and out.strip() == "Selected ollama/llama3.2:1b." and err == ""
    saved = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert saved["model"]["name"] == "llama3.2:1b"
    # Single-model policy: switching unloads the model that was loaded before.
    unloads = [r for r in fake_ollama.requests if r["path"] == "/api/generate"]
    assert [u["payload"] for u in unloads] == [{"model": "qwen2.5:1.5b", "keep_alive": 0}]

    code, out, err = cli(capsys, home, "models", "list")
    assert code == 0 and "* ollama/llama3.2:1b" in out

    code, out, err = cli(capsys, home, "models", "use", "no-such-model")
    assert code == 1 and out == "" and "was not found on any provider" in err and "ibi models" in err

    code, out, err = cli(capsys, home, "models", "use", "llama3.2:1b", "--provider", "openai")
    assert code == 1 and "Unknown provider 'openai'" in err

    code, out, err = cli(capsys, home, "models", "use", "gpt-4o", "--provider", "ollama")
    assert code == 1 and "is not available from provider 'ollama'" in err
    assert json.loads(cfg_path.read_text(encoding="utf-8"))["model"]["name"] == "llama3.2:1b"

    fake_ollama.requests.clear()
    fake_ollama.loaded = ["qwen2.5:0.5b", "llama3.2:1b"]
    code, out, err = cli(capsys, home, "models", "unload")
    assert code == 0 and "Unloaded: qwen2.5:0.5b, llama3.2:1b" in out and err == ""
    assert sorted((r["payload"]["model"], r["payload"]["keep_alive"]) for r in fake_ollama.requests if r["path"] == "/api/generate") == [
        ("llama3.2:1b", 0),
        ("qwen2.5:0.5b", 0),
    ]

    fake_ollama.loaded = []
    code, out, err = cli(capsys, home, "models", "unload")
    assert code == 0 and out.strip() == "No models were loaded."


def test_models_list_when_ollama_is_down(capsys, tmp_path):
    home = tmp_path / "cli-home"
    write_config(home, base_url=f"http://127.0.0.1:{free_port()}")

    code, out, err = cli(capsys, home, "models")
    assert code == 0
    assert "No models available. Is Ollama running?" in out
    assert "! provider ollama:" in out

    code, out, _ = cli(capsys, home, "models", "list", "--json")
    data = json.loads(out)
    assert data["providers"][0]["available"] is False and data["models"] == []


# --------------------------------------------------------------------------
# mcp
# --------------------------------------------------------------------------
def test_mcp_list_without_and_with_servers(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)

    code, out, err = cli(capsys, home, "mcp", "list")
    assert code == 0 and out.strip() == "No MCP servers configured. Add them under Settings → MCP servers."

    code, out, err = cli(capsys, home, "mcp", "list", "--json")
    assert code == 0 and json.loads(out) == []

    write_config(
        home,
        base_url=fake_ollama.url,
        mcp_servers=[
            {"name": "broken", "command": "ibi-command-that-does-not-exist-xyz", "enabled": True},
            {"name": "paused", "command": sys.executable, "args": ["-c", "pass"], "enabled": False},
        ],
    )
    code, out, err = cli(capsys, home, "mcp", "list", "--json")
    assert code == 0
    rows = {r["name"]: r for r in json.loads(out)}
    assert rows["broken"]["connected"] is False and rows["broken"]["tools"] == 0
    assert rows["broken"]["error"] and "Could not start" in rows["broken"]["error"]
    assert rows["paused"]["enabled"] is False and rows["paused"]["connected"] is False and rows["paused"]["error"] == ""

    code, out, _ = cli(capsys, home, "mcp", "list")
    assert code == 0
    assert "broken: not connected, 0 tool(s) — Could not start" in out
    assert "paused: disabled, 0 tool(s)" in out
    assert out.strip().splitlines()[-1].startswith("paused: disabled, 0 tool(s)")


def test_mcp_serve_speaks_jsonrpc_on_stdio(capsys, tmp_path, fake_ollama, monkeypatch):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)
    requests = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "time_now", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "terminal_run", "arguments": {"command": "echo hi"}}}),
        ]
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(requests + "\n"))
    code, out, _ = cli(capsys, home, "mcp", "serve")
    assert code == 0
    replies = [json.loads(line) for line in out.splitlines() if line.strip()]
    by_id = {r["id"]: r for r in replies}
    assert set(by_id) == {1, 2, 3, 4}
    assert by_id[1]["result"]["serverInfo"]["name"] == "ibi"
    assert by_id[2]["result"] == {}
    assert "It's " in by_id[3]["result"]["content"][0]["text"] and by_id[3]["result"]["isError"] is False
    refused = by_id[4]["result"]
    assert refused["isError"] is True and "requires interactive approval" in refused["content"][0]["text"]


# --------------------------------------------------------------------------
# plugins
# --------------------------------------------------------------------------
def test_plugins_list_load_and_unload(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    cfg_path = write_config(home, base_url=fake_ollama.url)

    code, out, err = cli(capsys, home, "plugins")
    assert code == 0 and "No plugins found. Drop a plugin folder into: " + str(home.resolve() / "plugins") in out

    shutil.copytree(EXAMPLE_NOTES, home / "plugins" / "notes")
    code, out, err = cli(capsys, home, "plugins", "list")
    assert code == 0 and out.strip().startswith("notes 1.0.0 [available] — ")

    code, out, err = cli(capsys, home, "plugins", "list", "--json")
    data = json.loads(out)
    assert data["dirs"] == [str(home.resolve() / "plugins")]
    row = data["plugins"][0]
    assert row["name"] == "notes" and row["enabled"] is False and row["loaded"] is False and row["error"] == ""

    code, out, err = cli(capsys, home, "plugins", "load", "notes")
    assert code == 0 and out.strip() == "notes: loaded." and err == ""
    assert json.loads(cfg_path.read_text(encoding="utf-8"))["plugins"]["enabled"] == ["notes"]
    # A fresh CLI process does not import plugins, so it reports the plugin as enabled for the next start.
    code, out, err = cli(capsys, home, "plugins", "list")
    assert code == 0 and out.strip().startswith("notes 1.0.0 [enabled] — ")
    code, out, err = cli(capsys, home, "plugins", "list", "--json")
    row = json.loads(out)["plugins"][0]
    assert row["enabled"] is True and row["loaded"] is False

    code, out, err = cli(capsys, home, "plugins", "load", "ghost")
    assert code == 1 and out == "" and "was not found" in err and "ghost" in err
    assert json.loads(cfg_path.read_text(encoding="utf-8"))["plugins"]["enabled"] == ["notes"]

    code, out, err = cli(capsys, home, "plugins", "unload", "notes")
    assert code == 0 and out.strip() == "notes: unloaded." and err == ""
    assert json.loads(cfg_path.read_text(encoding="utf-8"))["plugins"]["enabled"] == []
    code, out, err = cli(capsys, home, "plugins", "list")
    assert "[available]" in out

    code, out, err = cli(capsys, home, "plugins", "unload", "notes")
    assert code == 1 and out == "" and err.strip() == "error: Plugin 'notes' was not loaded."


# --------------------------------------------------------------------------
# speech
# --------------------------------------------------------------------------
def test_speak_writes_wav_with_out(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)
    if detect_backend(load_config(get_paths(home))) is None:
        pytest.skip("no offline TTS backend on this machine")

    out_wav = tmp_path / "hello.wav"
    code, out, err = cli(capsys, home, "speak", "Hello", "from", "IBI", "--out", str(out_wav))
    assert code == 0 and err == ""
    assert out.strip() == str(out_wav) and out_wav.is_file()
    data = out_wav.read_bytes()
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE" and len(data) > 2000

    code, out, err = cli(capsys, home, "speak", "   ")
    assert code == 1 and out == "" and "Nothing to speak" in err


def test_transcribe_reports_missing_file(capsys, tmp_path, fake_ollama):
    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)
    missing = tmp_path / "nope.wav"

    code, out, err = cli(capsys, home, "transcribe", str(missing))
    assert code == 1 and out == "" and f"error: Audio file not found: {missing}" in err
    assert not (home / "ibi.db").exists()  # rejected before any service or database is created


def test_transcribe_success_and_stt_error(capsys, tmp_path, fake_ollama, monkeypatch):
    from ibi.speech.stt import STTError, WhisperSTT

    home = tmp_path / "cli-home"
    write_config(home, base_url=fake_ollama.url)
    audio = tmp_path / "clip.wav"
    audio.write_bytes(b"RIFF....WAVEfake")

    calls: list[dict] = []

    def fake_transcribe(self, audio_path, *, language=None):
        calls.append({"path": Path(audio_path), "language": language})
        return {"text": "hello world", "language": "en", "duration": 1.0, "segments": []}

    monkeypatch.setattr(WhisperSTT, "transcribe", fake_transcribe)
    code, out, err = cli(capsys, home, "transcribe", str(audio))
    assert code == 0 and out.strip() == "hello world" and err == ""
    assert calls == [{"path": audio, "language": "en"}]

    code, out, err = cli(capsys, home, "transcribe", str(audio), "--language", "de", "--json")
    assert code == 0 and json.loads(out)["text"] == "hello world"
    assert calls[-1]["language"] == "de"

    def failing_transcribe(self, audio_path, *, language=None):
        raise STTError("Speech recognition is disabled in Settings → Speech.")

    monkeypatch.setattr(WhisperSTT, "transcribe", failing_transcribe)
    code, out, err = cli(capsys, home, "transcribe", str(audio))
    assert code == 1 and out == "" and err.strip() == "error: Speech recognition is disabled in Settings → Speech."


# --------------------------------------------------------------------------
# widget
# --------------------------------------------------------------------------
def test_widget_command_delegates_to_run_widget(capsys, tmp_path, monkeypatch):
    home = tmp_path / "cli-home"
    try:
        import ibi.widget as widget_mod
    except ImportError:
        code, out, err = cli(capsys, home, "widget")
        assert code == 1 and "Tkinter is not available" in err
        return

    seen: dict = {}

    def fake_run_widget(*, paths=None, conversation_id=None):
        seen["home"] = paths.home
        seen["conversation_id"] = conversation_id
        return 0

    monkeypatch.setattr(widget_mod, "run_widget", fake_run_widget)
    code, out, err = cli(capsys, home, "widget", "--conversation", "conv-123")
    assert code == 0 and out == "" and err == ""
    assert seen == {"home": home.resolve(), "conversation_id": "conv-123"}
    assert (home / "logs").is_dir()


# --------------------------------------------------------------------------
# serve
# --------------------------------------------------------------------------
def test_serve_answers_http_from_a_subprocess(tmp_path, fake_ollama):
    """`python -m ibi serve` must actually serve requests, not only print its URL and bind the port."""
    home = tmp_path / "serve-home"
    write_config(home, base_url=fake_ollama.url)
    port = json.loads((home / "config.json").read_text(encoding="utf-8"))["server"]["port"]
    env = dict(os.environ)
    env.update({"IBI_HOME": str(home), "PYTHONUTF8": "1"})
    env.pop("IBI_API_TOKEN", None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "ibi", "--home", str(home), "serve", "--port", str(port), "--no-browser"],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        body = ""
        deadline = time.time() + 40
        while time.time() < deadline and proc.poll() is None:
            try:
                # A refused loopback connect stalls ~2 s on Windows; poll the port with a short timeout first.
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    pass
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as res:
                    assert res.status == 200
                    body = res.read().decode("utf-8")
                    break
            except OSError:
                time.sleep(0.25)
        assert '<meta name="ibi-token" content="' in body, "the web UI was never served"
        assert "IBI — Intelligent Personal Assistant" in body
    finally:
        proc.terminate()
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
