"""Offline speech: faster-whisper STT, SAPI/piper/espeak-ng TTS, wake-word loop."""

from .stt import STTError, WhisperSTT, whisper_available
from .tts import TTSError, detect_backend, play_audio, sapi_voices, synthesize, synthesize_bytes
from .wake import VoiceError, VoiceLoop, detect_wake, normalize_transcript, record_fixed, record_utterance

__all__ = [
    "STTError",
    "TTSError",
    "VoiceError",
    "VoiceLoop",
    "WhisperSTT",
    "detect_backend",
    "detect_wake",
    "normalize_transcript",
    "play_audio",
    "record_fixed",
    "record_utterance",
    "sapi_voices",
    "synthesize",
    "synthesize_bytes",
    "whisper_available",
]
