"""Offline speech: Whisper STT wrapper and SAPI/piper/espeak-ng TTS wrappers (no models or audio devices needed)."""

from __future__ import annotations

import io
import struct
import subprocess
import threading
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

import ibi.speech.tts as tts
import ibi.speech.wake as wake
from ibi.speech.stt import STTError, WhisperSTT, whisper_available
from ibi.speech.tts import (
    MAX_TTS_CHARS,
    TTSError,
    backend_available,
    detect_backend,
    play_audio,
    synthesize,
    synthesize_bytes,
)


# --------------------------------------------------------------------------
# STT
# --------------------------------------------------------------------------
class _FakeInfo:
    language = "en"
    language_probability = 0.981
    duration = 1.234


class _FakeModel:
    def __init__(self, *, fail_vad: bool = False, error: Exception | None = None, text: str = " hello world  again "):
        self.calls: list[dict] = []
        self.fail_vad = fail_vad
        self.error = error
        self.text = text

    def transcribe(self, path, **kwargs):
        self.calls.append({"path": path, **kwargs})
        if self.error is not None:
            raise self.error
        if kwargs.get("vad_filter") and self.fail_vad:
            raise RuntimeError("VAD model is missing")

        class _Segments:
            def __iter__(self):
                return iter([SimpleNamespace(text=" hello world "), SimpleNamespace(text=" again ")])

        return _Segments(), _FakeInfo()


def _use_model(monkeypatch, model: _FakeModel) -> None:
    monkeypatch.setattr(WhisperSTT, "load", lambda self: model)


def test_whisper_available_reports_module_state():
    ok, detail = whisper_available()
    assert isinstance(ok, bool) and detail
    if ok:
        assert detail != ""
    else:
        assert "faster-whisper" in detail and "pip install" in detail


def test_transcribe_returns_normalized_result_and_retries_without_vad(monkeypatch, tmp_path, make_config):
    cfg = make_config()
    cfg.speech.stt_model = "tiny.en"
    model = _FakeModel(fail_vad=True, text=" hello world  again ")
    _use_model(monkeypatch, model)
    audio = tmp_path / "clip.wav"
    audio.write_bytes(b"RIFF")

    result = WhisperSTT(cfg).transcribe(audio)
    assert result == {
        "text": "hello world again",
        "language": "en",
        "language_probability": 0.981,
        "duration": 1.23,
        "model": "tiny.en",
    }
    assert len(model.calls) == 2
    first, second = model.calls
    assert first["vad_filter"] is True and second["vad_filter"] is False
    for call in model.calls:
        assert call["path"] == str(audio)
        assert call["language"] == "en"  # taken from config speech.stt_language
        assert call["beam_size"] == 1 and call["condition_on_previous_text"] is False

    # Explicit language wins; an empty one lets Whisper auto-detect (language=None).
    model.fail_vad = False
    WhisperSTT(cfg).transcribe(audio, language="de")
    assert model.calls[-1]["language"] == "de" and len(model.calls) == 3  # no VAD retry needed
    WhisperSTT(cfg).transcribe(audio, language="")
    assert model.calls[-1]["language"] is None


def test_transcribe_maps_failures_to_readable_stterror(monkeypatch, tmp_path, make_config):
    audio = tmp_path / "clip.wav"
    audio.write_bytes(b"RIFF")
    cfg = make_config()

    _use_model(monkeypatch, _FakeModel(error=TypeError("open() got an unexpected keyword argument 'metadata_errors'")))
    with pytest.raises(STTError) as exc:
        WhisperSTT(cfg).transcribe(audio)
    assert 'pip install "av<19"' in str(exc.value)

    _use_model(monkeypatch, _FakeModel(error=ValueError("decoder exploded")))
    with pytest.raises(STTError) as exc:
        WhisperSTT(cfg).transcribe(audio)
    assert str(exc.value) == "Transcription failed: decoder exploded"


def test_transcribe_rejects_empty_and_disabled(monkeypatch, make_config):
    cfg = make_config()
    with pytest.raises(STTError) as exc:
        WhisperSTT(cfg).transcribe_bytes(b"")
    assert "No audio was received" in str(exc.value)

    cfg.speech.stt_backend = "none"
    with pytest.raises(STTError) as exc:
        WhisperSTT(cfg).load()
    assert "disabled in settings" in str(exc.value)


def test_transcribe_bytes_uses_and_removes_a_temp_file(monkeypatch, make_config):
    cfg = make_config()
    seen: dict = {}

    class _TempModel:
        def transcribe(self, path, **kwargs):
            seen["path"] = path
            seen["existed"] = Path(path).is_file()
            seen["data"] = Path(path).read_bytes()
            return [SimpleNamespace(text="from bytes")], _FakeInfo()

    _use_model(monkeypatch, _TempModel())
    result = WhisperSTT(cfg).transcribe_bytes(b"RIFFfake-audio", suffix=".webm", language="en")
    assert result["text"] == "from bytes"
    assert seen["existed"] is True and seen["data"] == b"RIFFfake-audio"
    assert seen["path"].endswith(".webm")
    assert not Path(seen["path"]).exists()


# --------------------------------------------------------------------------
# TTS
# --------------------------------------------------------------------------
def test_detect_backend_respects_disabled_and_missing_engines(make_config, monkeypatch):
    cfg = make_config()
    cfg.speech.tts_backend = "none"
    assert detect_backend(cfg) is None
    with pytest.raises(TTSError) as exc:
        synthesize("hello", "out.wav", cfg)
    assert "No offline text-to-speech engine is available" in str(exc.value)

    cfg.speech.tts_backend = "piper"
    cfg.speech.piper_model = ""
    monkeypatch.setattr(tts.shutil, "which", lambda name: None)
    assert detect_backend(cfg) is None

    cfg.speech.tts_backend = "espeak-ng"
    assert detect_backend(cfg) is None  # espeak is not on PATH in this test
    monkeypatch.setattr(tts.shutil, "which", lambda name: "/usr/bin/espeak-ng" if name == "espeak-ng" else None)
    assert detect_backend(cfg) == "espeak-ng"
    assert backend_available("nonsense", cfg) is False


def test_sapi_backend_only_on_windows(make_config):
    cfg = make_config()
    cfg.speech.tts_backend = "sapi"
    assert backend_available("sapi", cfg) == (tts.sys.platform == "win32")


def test_piper_requires_binary_and_model_file(make_config, monkeypatch, tmp_path):
    cfg = make_config()
    cfg.speech.tts_backend = "piper"
    model = tmp_path / "voice.onnx"
    monkeypatch.setattr(tts.shutil, "which", lambda name: "/usr/bin/piper" if name == "piper" else None)
    cfg.speech.piper_model = str(model)
    assert backend_available("piper", cfg) is False  # model file does not exist yet
    model.write_bytes(b"onnx")
    assert backend_available("piper", cfg) is True

    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        Path(cmd[cmd.index("--output_file") + 1]).write_bytes(b"RIFF" + b"\0" * 100)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(tts.subprocess, "run", fake_run)
    out = synthesize("  Hello   piper  ", tmp_path / "piper.wav", cfg)
    assert out == tmp_path / "piper.wav" and out.stat().st_size == 104
    assert captured["cmd"][:4] == ["/usr/bin/piper", "--model", str(model), "--output_file"]
    assert captured["kwargs"]["input"] == "Hello piper" and captured["kwargs"]["timeout"] == 120


def test_espeak_command_and_failures(make_config, monkeypatch, tmp_path):
    cfg = make_config()
    cfg.speech.tts_backend = "espeak-ng"
    cfg.speech.tts_voice = "en-us"
    cfg.speech.tts_rate = 175
    monkeypatch.setattr(tts.shutil, "which", lambda name: "/usr/bin/espeak-ng" if name == "espeak-ng" else None)

    seen: dict = {}

    def ok_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        Path(cmd[cmd.index("-w") + 1]).write_bytes(b"RIFF" + b"\0" * 80)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(tts.subprocess, "run", ok_run)
    out = synthesize("Hello   world", tmp_path / "espeak.wav", cfg)
    assert seen["cmd"] == ["/usr/bin/espeak-ng", "-w", str(out), "-s", "175", "-v", "en-us", "Hello world"]
    assert seen["kwargs"]["timeout"] == 60 and seen["kwargs"]["capture_output"] is True

    # No voice configured -> the -v flag is omitted.
    cfg.speech.tts_voice = ""
    synthesize("Hi", tmp_path / "espeak2.wav", cfg)
    assert "-v" not in seen["cmd"] and seen["cmd"][-1] == "Hi"

    def failing_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "espeak: bad voice\nsecond line")

    monkeypatch.setattr(tts.subprocess, "run", failing_run)
    with pytest.raises(TTSError) as exc:
        synthesize("Hi", tmp_path / "espeak3.wav", cfg)
    assert str(exc.value) == "espeak-ng failed: espeak: bad voice\nsecond line"  # only the tail of stderr is kept

    def silent_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(tts.subprocess, "run", silent_run)
    with pytest.raises(TTSError) as exc:
        synthesize("Hi", tmp_path / "espeak4.wav", cfg)
    assert "produced no audio" in str(exc.value)

    def timed_out_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 60)

    monkeypatch.setattr(tts.subprocess, "run", timed_out_run)
    with pytest.raises(TTSError) as exc:
        synthesize("Hi", tmp_path / "espeak5.wav", cfg)
    assert "espeak-ng failed" in str(exc.value)


def test_synthesize_validates_text_length_and_bytes(make_config, monkeypatch, tmp_path):
    cfg = make_config()
    cfg.speech.tts_backend = "espeak-ng"
    monkeypatch.setattr(tts.shutil, "which", lambda name: "/usr/bin/espeak-ng" if name == "espeak-ng" else None)
    spoken: list[str] = []

    def ok_run(cmd, **kwargs):
        spoken.append(cmd[-1])
        Path(cmd[cmd.index("-w") + 1]).write_bytes(b"RIFF" + b"\0" * 80)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(tts.subprocess, "run", ok_run)

    with pytest.raises(TTSError) as exc:
        synthesize("  \n\t ", tmp_path / "empty.wav", cfg)
    assert "no text to speak" in str(exc.value)

    long_text = "word " * 1500  # 7500 chars, over the 4000 limit
    synthesize(long_text, tmp_path / "long.wav", cfg)
    assert len(spoken[-1]) <= MAX_TTS_CHARS + 1 and spoken[-1].endswith("…")
    assert "  " not in spoken[-1]

    data = synthesize_bytes("Hello bytes", cfg)
    assert data[:4] == b"RIFF" and data[-4:] == b"\0\0\0\0"
    assert spoken[-1] == "Hello bytes"


def test_play_audio_returns_false_when_no_player(monkeypatch, tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    if tts.sys.platform == "win32":
        pytest.skip("Windows uses the winsound API instead of an external player")
    monkeypatch.setattr(tts.shutil, "which", lambda name: None)
    assert play_audio(wav) is False


# --------------------------------------------------------------------------
# Wake word, microphone capture and the voice loop
# --------------------------------------------------------------------------
def test_detect_wake_matches_whole_words_and_returns_the_command():
    words = ["ibi", "hey ibi", "ok ibi"]
    assert wake.detect_wake("Hey IBI, what time is it?", words) == "what time is it?"
    assert wake.detect_wake("hey ibi", words) == ""
    assert wake.detect_wake("  OK   ibi... open the notes  ", words) == "open the notes"
    assert wake.detect_wake("vibe check", words) is None  # 'ibi' inside another word does not count
    assert wake.detect_wake("", words) is None
    assert wake.detect_wake("hello there", words) is None


class _FakeStream:
    def __init__(self, blocks):
        self._blocks = list(blocks)
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, _size):
        self.reads += 1
        if not self._blocks:
            raise AssertionError("record_utterance read past the end of the fake audio")
        return self._blocks.pop(0), False


def _tone(level: int = 4000) -> bytes:
    return struct.pack("<h", level) * 800  # one 50 ms block at 16 kHz


SILENCE = b"\x00\x00" * 800


def test_record_utterance_returns_empty_when_nobody_speaks(make_config, monkeypatch):
    stream = _FakeStream([SILENCE] * 10)
    monkeypatch.setattr(wake, "_open_stream", lambda rate, block: stream)
    assert wake.record_utterance(make_config(), start_timeout=0.2) == b""
    assert stream.reads == 4  # 0.2 s / 50 ms blocks


def test_record_utterance_captures_speech_until_silence(make_config, monkeypatch):
    cfg = make_config({"speech": {"vad_threshold": 0.02, "silence_sec": 0.2, "sample_rate": 16000}})
    blocks = [SILENCE, _tone(), _tone(), SILENCE, SILENCE, SILENCE, SILENCE, SILENCE]
    stream = _FakeStream(blocks)
    seen: dict = {}
    monkeypatch.setattr(wake, "_open_stream", lambda rate, block: seen.update(rate=rate, block=block) or stream)
    wav = wake.record_utterance(cfg)
    assert seen == {"rate": 16000, "block": 800}
    assert stream.reads == 7  # leading silence + 2 loud + 4 trailing silent blocks (0.2 s)
    assert wav[:4] == b"RIFF"
    with wave.open(io.BytesIO(wav), "rb") as wf:
        assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (16000, 1, 2)
        assert wf.getnframes() == 800 * 6


def test_record_utterance_wraps_capture_errors(make_config, monkeypatch):
    class _BrokenStream:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, _size):
            raise RuntimeError("device disconnected")

    monkeypatch.setattr(wake, "_open_stream", lambda rate, block: _BrokenStream())
    with pytest.raises(wake.VoiceError) as exc:
        wake.record_utterance(make_config())
    assert "device disconnected" in str(exc.value)


class _FakeAgent:
    def __init__(self, replies):
        self.calls: list[tuple[str | None, str]] = []
        self.replies = list(replies)

    def handle(self, conversation_id, text):
        self.calls.append((conversation_id, text))
        return self.replies.pop(0)


def _reply(conversation_id: str, content: str, approval=None):
    return SimpleNamespace(conversation_id=conversation_id, message={"content": content}, approval=approval)


def _fake_voice_services(make_config, transcriptions, replies):
    def _transcribe(wav, **kw):
        if not transcriptions:
            raise KeyboardInterrupt  # not caught by the loop: fail the test instead of spinning forever
        return {"text": transcriptions.pop(0)}

    return SimpleNamespace(config=make_config(), stt=SimpleNamespace(transcribe_bytes=_transcribe), agent=_FakeAgent(replies))


def test_voice_loop_waits_for_wake_word_and_keeps_the_conversation(monkeypatch, capsys, make_config):
    services = _fake_voice_services(
        make_config,
        transcriptions=["just talking to myself", "hey ibi, what time is it?", "hey ibi, and tomorrow?"],
        replies=[_reply("c1", "It's noon."), _reply("c1", "Let me check.")],
    )
    monkeypatch.setattr(wake, "record_utterance", lambda cfg, **kw: b"RIFF-fake-wav")
    loop = wake.VoiceLoop(services)
    spoken: list[str] = []
    monkeypatch.setattr(loop, "speak", lambda text: spoken.append(text) or True)

    loop.run_forever(threading.Event(), once=True, echo=True)
    first = capsys.readouterr().out
    assert "you> what time is it?" in first and "ibi> It's noon." in first
    assert services.agent.calls == [(None, "what time is it?")]
    assert loop.conversation_id == "c1" and spoken == ["It's noon."]

    loop.run_forever(threading.Event(), once=True)
    capsys.readouterr()
    assert services.agent.calls[-1] == ("c1", "and tomorrow?")
    assert spoken[-1] == "Let me check."


def test_voice_loop_skips_silence_and_mentions_approval(monkeypatch, capsys, make_config):
    services = _fake_voice_services(
        make_config,
        transcriptions=["open example.com"],
        replies=[_reply("c2", "I need permission first.", approval={"id": "t1", "tool": "web_open"})],
    )
    audio = [b"", b"RIFF-fake-wav"]
    monkeypatch.setattr(wake, "record_utterance", lambda cfg, **kw: audio.pop(0))
    loop = wake.VoiceLoop(services)
    spoken: list[str] = []
    monkeypatch.setattr(loop, "speak", lambda text: spoken.append(text) or True)

    loop.run_forever(threading.Event(), wake_only=False, once=True, echo=True)
    out = capsys.readouterr().out
    assert services.agent.calls == [(None, "open example.com")]
    assert "you> open example.com" in out
    assert "approve it in the IBI web UI" in out
    assert len(spoken) == 1 and "approve it in the IBI web UI" in spoken[0]


def test_voice_loop_listen_once_returns_none_on_silence(monkeypatch, make_config):
    services = _fake_voice_services(make_config, ["hello"], [])
    monkeypatch.setattr(wake, "record_utterance", lambda cfg, **kw: b"")
    loop = wake.VoiceLoop(services)
    assert loop.listen_once() is None
    monkeypatch.setattr(wake, "record_utterance", lambda cfg, **kw: b"RIFF")
    assert loop.listen_once() == {"text": "hello"}
