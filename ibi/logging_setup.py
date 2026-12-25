"""Logging with secret redaction and rotation."""

from __future__ import annotations

import logging
import os
import re
import sys
from collections.abc import Iterable
from logging.handlers import RotatingFileHandler
from pathlib import Path

_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password|authorization)(\s*[\"']?\s*[:=]\s*[\"']?)([^\s\"'&,}]{6,})"),
]


class Redactor:
    """Replaces credential-looking strings with ``[redacted]``."""

    def __init__(self, extra_values: Iterable[str] = ()):
        self._values: list[str] = sorted(
            {v for v in extra_values if isinstance(v, str) and len(v) >= 6}, key=len, reverse=True
        )

    def redact(self, text: str) -> str:
        if not text:
            return text
        out = text
        for value in self._values:
            if value in out:
                out = out.replace(value, "[redacted]")
        out = _PATTERNS[0].sub(r"\1 [redacted]", out)
        out = _PATTERNS[3].sub("[redacted]", out)
        for pat in (_PATTERNS[1], _PATTERNS[2], _PATTERNS[4]):
            out = pat.sub("[redacted]", out)
        out = _PATTERNS[5].sub(r"\1\2[redacted]", out)
        return out


_redactor = Redactor()


def configure_redaction(values: Iterable[str] = ()) -> Redactor:
    """Add known secret values (e.g. from SecretStore) to the global redactor."""
    global _redactor
    existing = list(_redactor._values) + list(values)
    _redactor = Redactor(existing)
    return _redactor


def redact(text: str) -> str:
    return _redactor.redact(text)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            record.msg = _redactor.redact(message)
            record.args = ()
        except Exception:
            pass
        return True


def setup_logging(logs_dir: str | Path, level: str = "INFO", *, console: bool = True) -> logging.Logger:
    logger = logging.getLogger("ibi")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    redacting = RedactingFilter()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    log_path = Path(logs_dir) / "ibi.log"
    wanted = os.path.normcase(os.path.abspath(str(log_path)))
    file_handlers = [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]
    if not any(os.path.normcase(os.path.abspath(h.baseFilename)) == wanted for h in file_handlers):
        for handler in file_handlers:  # re-initialised for another IBI_HOME in the same process
            logger.removeHandler(handler)
            handler.close()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(redacting)
        logger.addHandler(fh)
    if console and not any(getattr(h, "_ibi_console", False) for h in logger.handlers):
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        sh.addFilter(redacting)
        sh._ibi_console = True  # type: ignore[attr-defined]
        logger.addHandler(sh)
    return logger
