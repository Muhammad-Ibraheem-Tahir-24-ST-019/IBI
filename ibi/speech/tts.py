"""Offline text-to-speech: Windows SAPI (built in), piper or espeak-ng on Linux."""

from __future__ import annotations

import base64
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ..config import Config

MAX_TTS_CHARS = 4000
_log = logging.getLogger("ibi.tts")


class TTSError(RuntimeError):
    """Speech synthesis failed or no backend is available."""


def _run_powershell(script: str, *, stdin_text: str | None = None, timeout: float = 40) -> subprocess.CompletedProcess[str]:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def sapi_voices() -> list[str]:
    if sys.platform != "win32":
        return []
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name };"
        "$s.Dispose()"
    )
    try:
        proc = _run_powershell(script, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


def _sapi_rate(rate: int) -> int:
    # SAPI's Rate is -10..10; 180 words/min (SAPI 0) +/- 20 wpm per step.
    return max(-10, min(10, round((int(rate) - 180) / 20)))


def _sapi_synthesize(text: str, out_path: Path, voice: str, rate: int) -> None:
    script_lines = [
        "Add-Type -AssemblyName System.Speech",
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
        f"$s.Rate = {_sapi_rate(rate)}",
    ]
    if voice:
        installed = sapi_voices()
        if voice not in installed:
            raise TTSError(
                f"The SAPI voice '{voice}' is not installed. Available voices: {', '.join(installed) or '(none)'}."
            )
        script_lines.append(f"$s.SelectVoice('{voice.replace(chr(39), chr(39) * 2)}')")
    safe_path = str(out_path).replace("'", "''")
    script_lines += [
        f"$s.SetOutputToWaveFile('{safe_path}')",
        "$text = [Console]::In.ReadToEnd()",
        "$s.Speak($text)",
        "$s.Dispose()",
    ]
    proc = _run_powershell("\n".join(script_lines), stdin_text=text)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:300]
        raise TTSError(f"Windows speech synthesis failed: {detail or 'unknown error'}")


def _piper_synthesize(text: str, out_path: Path, model: str, rate: int) -> None:
    exe = shutil.which("piper")
    if not exe:
        raise TTSError("piper was not found on PATH.")
    if not model or not Path(model).expanduser().is_file():
        raise TTSError("No piper voice model is configured. Set speech.piper_model to a downloaded .onnx voice file.")
    cmd = [exe, "--model", str(Path(model).expanduser()), "--output_file", str(out_path)]
    try:
        proc = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TTSError(f"piper failed: {exc}") from exc
    if proc.returncode != 0:
        raise TTSError(f"piper failed: {(proc.stderr or '').strip()[:300] or 'unknown error'}")


def _espeak_synthesize(text: str, out_path: Path, voice: str, rate: int) -> None:
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        raise TTSError("espeak-ng was not found on PATH.")
    cmd = [exe, "-w", str(out_path), "-s", str(int(rate))]
    if voice:
        cmd += ["-v", voice]
    cmd += [text]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TTSError(f"espeak-ng failed: {exc}") from exc
    if proc.returncode != 0:
        raise TTSError(f"espeak-ng failed: {(proc.stderr or '').strip()[:300] or 'unknown error'}")


def backend_available(backend: str, config: Config, *, probe_sapi: bool = False) -> bool:
    if backend == "sapi":
        if sys.platform != "win32":
            return False
        return bool(sapi_voices()) if probe_sapi else True
    if backend == "piper":
        model = config.speech.piper_model
        return bool(shutil.which("piper")) and bool(model) and Path(model).expanduser().is_file()
    if backend == "espeak-ng":
        return bool(shutil.which("espeak-ng") or shutil.which("espeak"))
    return False


def detect_backend(config: Config) -> str | None:
    requested = (config.speech.tts_backend or "auto").lower()
    if requested == "none":
        return None
    if requested != "auto":
        return requested if backend_available(requested, config) else None
    order = ("sapi", "piper", "espeak-ng") if sys.platform == "win32" else ("piper", "espeak-ng")
    for candidate in order:
        if backend_available(candidate, config):
            return candidate
    return None


def synthesize(text: str, out_path: str | Path, config: Config) -> Path:
    """Synthesize ``text`` into a WAV file at ``out_path``. Returns the path."""
    clean = " ".join(str(text or "").split())
    if not clean:
        raise TTSError("There is no text to speak.")
    if len(clean) > MAX_TTS_CHARS:
        clean = clean[:MAX_TTS_CHARS].rsplit(" ", 1)[0] + "…"
    backend = detect_backend(config)
    if backend is None:
        raise TTSError(
            "No offline text-to-speech engine is available. Windows uses the built-in SAPI voices; "
            "on Linux install espeak-ng (sudo apt install espeak-ng) or piper with a voice model."
        )
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    speech = config.speech
    if backend == "sapi":
        _sapi_synthesize(clean, out, speech.tts_voice, speech.tts_rate)
    elif backend == "piper":
        _piper_synthesize(clean, out, speech.piper_model, speech.tts_rate)
    elif backend == "espeak-ng":
        _espeak_synthesize(clean, out, speech.tts_voice, speech.tts_rate)
    else:
        raise TTSError(f"Unknown TTS backend '{backend}'.")
    if not out.exists() or out.stat().st_size <= 44:
        raise TTSError(f"The {backend} backend produced no audio.")
    return out


def synthesize_bytes(text: str, config: Config) -> bytes:
    """Synthesize to WAV bytes using a temporary file that is removed afterwards."""
    fd, name = tempfile.mkstemp(prefix="ibi-tts-", suffix=".wav")
    os.close(fd)
    Path(name).unlink(missing_ok=True)
    try:
        out = synthesize(text, name, config)
        return out.read_bytes()
    finally:
        Path(name).unlink(missing_ok=True)


def play_audio(path: str | Path) -> bool:
    """Play a WAV file through the default output device. Returns True on success."""
    target = str(path)
    if sys.platform == "win32":
        try:
            import winsound

            winsound.PlaySound(target, winsound.SND_FILENAME)
            return True
        except Exception as exc:
            _log.warning("Could not play audio: %s", exc)
            return False
    for cmd in (
        ["paplay", target],
        ["aplay", "-q", target],
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", target],
        ["mpv", "--no-video", "--really-quiet", target],
    ):
        if shutil.which(cmd[0]):
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
                if proc.returncode == 0:
                    return True
            except (OSError, subprocess.TimeoutExpired):
                continue
    _log.warning("No audio player (paplay/aplay/ffplay/mpv) is available.")
    return False
