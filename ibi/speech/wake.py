"""Microphone capture and wake-word handling (optional: needs sounddevice + faster-whisper)."""

from __future__ import annotations

import array
import io
import logging
import math
import re
import threading
import time
import wave
from typing import Any

from ..config import Config

_log = logging.getLogger("ibi.wake")
_PUNCT_RE = re.compile(r"[^\w\s]")


class VoiceError(RuntimeError):
    """Microphone capture is unavailable or failed."""


def normalize_transcript(text: str) -> str:
    return " ".join((text or "").lower().split())


def detect_wake(text: str, wake_words: list[str] | tuple[str, ...]) -> str | None:
    """Return the command following a wake word, or None if no wake word was heard.

    An empty string means the wake word was heard on its own.
    """
    norm = normalize_transcript(text)
    if not norm:
        return None
    for word in sorted((normalize_transcript(w) for w in wake_words), key=len, reverse=True):
        if not word:
            continue
        search_from = 0
        while True:
            idx = norm.find(word, search_from)
            if idx == -1:
                break
            before = norm[idx - 1] if idx > 0 else " "
            end = idx + len(word)
            after = norm[end] if end < len(norm) else " "
            if not before.isalnum() and not after.isalnum():
                remainder = norm[end:].strip()
                remainder = re.sub(r"^[\s,.:;!?\-–—]+", "", remainder)
                return remainder.strip()
            search_from = idx + 1
    return None


def _rms(chunk: bytes) -> float:
    samples = array.array("h")
    samples.frombytes(chunk[: len(chunk) - (len(chunk) % 2)])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0


def _to_wav(pcm: bytes, sample_rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buffer.getvalue()


def _open_stream(sample_rate: int, block: int) -> Any:
    try:
        import sounddevice as sd  # type: ignore[import-not-found]
    except Exception as exc:
        raise VoiceError(
            'Microphone capture needs sounddevice: pip install "ibi-assistant[speech]" (and a working input device).'
        ) from exc
    try:
        return sd.RawInputStream(samplerate=sample_rate, channels=1, dtype="int16", blocksize=block)
    except Exception as exc:
        raise VoiceError(f"Could not open the microphone: {exc}") from exc


def record_fixed(config: Config, seconds: float = 5.0) -> bytes:
    """Record a fixed-length WAV clip (used by push-to-talk)."""
    cfg = config.speech
    sample_rate = int(cfg.sample_rate)
    seconds = max(0.5, min(float(seconds), 30.0))
    block = int(sample_rate * 0.05)
    pcm = bytearray()
    stream = _open_stream(sample_rate, block)
    try:
        with stream:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                data, _overflowed = stream.read(block)
                pcm.extend(bytes(data))
    except VoiceError:
        raise
    except Exception as exc:
        raise VoiceError(f"Microphone capture failed: {exc}") from exc
    return _to_wav(bytes(pcm), sample_rate)


def record_utterance(
    config: Config,
    *,
    start_timeout: float = 6.0,
    max_record_sec: float | None = None,
) -> bytes:
    """Record speech until ~silence is detected. Returns WAV bytes, or b"" if no speech started."""
    cfg = config.speech
    sample_rate = int(cfg.sample_rate)
    block = int(sample_rate * 0.05)
    step = block / sample_rate
    threshold = float(cfg.vad_threshold)
    silence_limit = float(cfg.silence_sec)
    record_limit = float(max_record_sec or cfg.max_record_sec)
    stream = _open_stream(sample_rate, block)
    pcm = bytearray()
    try:
        with stream:
            started = False
            waited = 0.0
            silence = 0.0
            recorded = 0.0
            while True:
                data, _ = stream.read(block)
                chunk = bytes(data)
                level = _rms(chunk)
                if not started:
                    waited += step
                    if level >= threshold:
                        started = True
                    elif waited >= start_timeout:
                        return b""
                    else:
                        continue
                pcm.extend(chunk)
                recorded += step
                if level < threshold:
                    silence += step
                else:
                    silence = 0.0
                if silence >= silence_limit or recorded >= record_limit:
                    break
                if recorded > 0.3 and level < threshold * 0.4 and silence >= silence_limit:
                    break
    except VoiceError:
        raise
    except Exception as exc:
        raise VoiceError(f"Microphone capture failed: {exc}") from exc
    if not pcm:
        return b""
    return _to_wav(bytes(pcm), sample_rate)


class VoiceLoop:
    """Hands-free loop: listen -> transcribe locally -> wake word -> agent -> optional spoken reply."""

    def __init__(self, services: Any, logger: logging.Logger | None = None):
        self.services = services
        self.log = logger or logging.getLogger("ibi.voice")
        self.conversation_id: str | None = None

    def speak(self, text: str) -> bool:
        from .tts import TTSError, play_audio, synthesize

        try:
            wav_path = self.services.paths.tmp_dir / "voice_reply.wav"
            synthesize(text, wav_path, self.services.config)
            return play_audio(wav_path)
        except TTSError as exc:
            self.log.warning("Spoken reply unavailable: %s", exc)
            return False

    def listen_once(self, *, start_timeout: float = 6.0) -> dict[str, Any] | None:
        """Capture one utterance and transcribe it. Returns the transcription dict or None on silence."""
        cfg = self.services.config
        wav = record_utterance(cfg, start_timeout=start_timeout)
        if not wav:
            return None
        return self.services.stt.transcribe_bytes(wav)

    def run_forever(
        self,
        stop_event: threading.Event,
        *,
        wake_only: bool = True,
        speak: bool = True,
        echo: bool = False,
        once: bool = False,
    ) -> None:
        """Listen until ``stop_event`` is set. ``once`` handles a single command and returns."""
        cfg = self.services.config
        self.log.info("Voice loop started (wake words: %s). Press Ctrl+C to stop.", ", ".join(cfg.speech.wake_words))
        while not stop_event.is_set():
            try:
                heard = self.listen_once()
                if not heard or not heard["text"]:
                    continue
                command: str | None
                if wake_only:
                    command = detect_wake(heard["text"], cfg.speech.wake_words)
                    if command is None:
                        continue
                    if not command:
                        follow_up = self.listen_once(start_timeout=8.0)
                        command = (follow_up or {}).get("text", "").strip()
                        if not command:
                            continue
                else:
                    command = heard["text"].strip()
                if not command:
                    continue
                self.log.info("Voice command: %s", command)
                response = self.services.agent.handle(self.conversation_id, command)
                self.conversation_id = response.conversation_id
                reply = response.message.get("content", "")
                if response.approval is not None:
                    reply = f"{reply} Please approve it in the IBI web UI (Activity) or in `ibi chat`."
                if echo:
                    print(f"you> {command}", flush=True)
                    print(f"ibi> {reply}", flush=True)
                if speak and reply:
                    self.speak(reply)
                if once:
                    return
            except VoiceError as exc:
                self.log.warning("Voice loop error: %s", exc)
                if stop_event.wait(2.0):
                    break
            except Exception as exc:  # keep listening on unexpected errors
                self.log.error("Voice loop error: %s", exc)
                if stop_event.wait(1.0):
                    break
