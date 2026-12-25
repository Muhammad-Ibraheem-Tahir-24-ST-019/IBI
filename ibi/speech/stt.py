"""Offline speech-to-text with faster-whisper (optional extra: ``pip install ibi-assistant[speech]``)."""

from __future__ import annotations

import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from ..config import Config


class STTError(RuntimeError):
    """Speech recognition is unavailable or failed."""


def whisper_available() -> tuple[bool, str]:
    try:
        import faster_whisper  # type: ignore[import-not-found]

        return True, str(getattr(faster_whisper, "__version__", "installed"))
    except Exception as exc:
        return False, f'not installed ({exc}); install faster-whisper with: pip install "ibi-assistant[speech]"'


class WhisperSTT:
    """Loads the whisper model lazily and keeps it warm between calls."""

    def __init__(self, config: Config, logger: logging.Logger | None = None):
        self.config = config
        self.log = logger or logging.getLogger("ibi.stt")
        self._model: Any = None
        self._model_name: str | None = None
        self._lock = threading.Lock()

    def load(self) -> Any:
        with self._lock:
            cfg = self.config.speech
            if self._model is not None and self._model_name == cfg.stt_model:
                return self._model
            if cfg.stt_backend == "none":
                raise STTError("Speech recognition is disabled in settings (speech.stt_backend=none).")
            try:
                from faster_whisper import WhisperModel  # type: ignore[import-not-found]
            except ImportError as exc:
                raise STTError('Speech recognition needs faster-whisper: pip install "ibi-assistant[speech]"') from exc
            try:
                self._model = WhisperModel(
                    cfg.stt_model,
                    device="cpu",
                    compute_type=cfg.stt_compute_type,
                    cpu_threads=int(cfg.stt_cpu_threads),
                )
            except Exception as exc:
                raise STTError(
                    f"Could not load the speech model '{cfg.stt_model}': {exc}. "
                    "The first run downloads the model from Hugging Face; check your internet connection."
                ) from exc
            self._model_name = cfg.stt_model
            self.log.info("Speech model '%s' loaded.", cfg.stt_model)
            return self._model

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self._model_name = None

    def transcribe(self, audio_path: str | os.PathLike[str], *, language: str | None = None) -> dict[str, Any]:
        model = self.load()
        cfg = self.config.speech
        lang = language if language is not None else (cfg.stt_language or "")
        kwargs: dict[str, Any] = {
            "language": lang or None,
            "beam_size": 1,
            "condition_on_previous_text": False,
        }
        try:
            try:
                segments, info = model.transcribe(str(audio_path), vad_filter=True, **kwargs)
                text = " ".join(segment.text.strip() for segment in segments).strip()
            except Exception:
                # Some faster-whisper builds lack the VAD model; retry without it.
                segments, info = model.transcribe(str(audio_path), vad_filter=False, **kwargs)
                text = " ".join(segment.text.strip() for segment in segments).strip()
        except STTError:
            raise
        except Exception as exc:
            if "metadata_errors" in str(exc):
                raise STTError(
                    'The installed PyAV version is too new for faster-whisper. Fix it with: pip install "av<19"'
                ) from exc
            raise STTError(f"Transcription failed: {exc}") from exc
        return {
            "text": " ".join(text.split()),
            "language": getattr(info, "language", "") or "",
            "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
            "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "model": cfg.stt_model,
        }

    def transcribe_bytes(self, data: bytes, *, suffix: str = ".wav", language: str | None = None) -> dict[str, Any]:
        if not data:
            raise STTError("No audio was received.")
        fd, name = tempfile.mkstemp(prefix="ibi-stt-", suffix=suffix)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            return self.transcribe(Path(name), language=language)
        finally:
            Path(name).unlink(missing_ok=True)
