"""Secret storage: API keys live in ``<IBI_HOME>/.env`` or the process environment.

Secrets are never written to ``config.json``, never returned by the API and are
redacted from logs.
"""

from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path

SECRET_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


class SecretError(ValueError):
    pass


class SecretStore:
    def __init__(self, env_file: str | os.PathLike[str]):
        self.env_file = Path(env_file)
        self._lock = threading.Lock()
        self._values: dict[str, str] = {}
        self._load()

    # ------------------------------------------------------------------ parse
    def _load(self) -> None:
        values: dict[str, str] = {}
        try:
            text = self.env_file.read_text(encoding="utf-8")
        except OSError:
            text = ""
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if SECRET_NAME_RE.match(key):
                values[key] = value
        self._values = values

    def _write(self) -> None:
        lines = [
            "# IBI secrets — keep this file private (never commit it).",
            "# Managed by IBI; you may also edit it by hand.",
        ]
        for key in sorted(self._values):
            value = self._values[key]
            if any(c in value for c in " \t#\"'"):
                value = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
            lines.append(f"{key}={value}")
        tmp = self.env_file.with_suffix(".env.tmp")
        self.env_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(tmp, self.env_file)
        if sys.platform != "win32":
            try:
                os.chmod(self.env_file, 0o600)
            except OSError:
                pass

    # ------------------------------------------------------------------- API
    def get(self, name: str, default: str = "") -> str:
        if not name:
            return default
        env_value = os.environ.get(name)
        if env_value:
            return env_value
        with self._lock:
            return self._values.get(name, default)

    def has(self, name: str) -> bool:
        return bool(self.get(name))

    def names(self) -> list[str]:
        out = set(self._values)
        out.update(k for k in os.environ if SECRET_NAME_RE.match(k) and os.environ.get(k))
        return sorted(out)

    def stored_names(self) -> list[str]:
        """Names saved in IBI's own .env file (does not include inherited environment variables)."""
        with self._lock:
            return sorted(self._values)

    def set(self, name: str, value: str) -> None:
        if not SECRET_NAME_RE.match(name or ""):
            raise SecretError("secret names must be UPPER_SNAKE_CASE (e.g. OPENAI_API_KEY)")
        if not isinstance(value, str) or not value.strip():
            raise SecretError("secret value must not be empty")
        if "\n" in value or "\r" in value or len(value) > 8000:
            raise SecretError("secret value is invalid")
        with self._lock:
            self._values[name] = value.strip()
            self._write()
        os.environ[name] = value.strip()

    def delete(self, name: str) -> bool:
        if not SECRET_NAME_RE.match(name or ""):
            return False
        with self._lock:
            existed = name in self._values
            self._values.pop(name, None)
            self._write()
        if existed and os.environ.get(name) is not None:
            # set() mirrors values into the process environment, so delete must revoke them there too.
            os.environ.pop(name, None)
        return existed

    def values(self) -> list[str]:
        """All known secret values (for log redaction)."""
        vals = set(self._values.values())
        for k, v in os.environ.items():
            if SECRET_NAME_RE.match(k) and v and _looks_sensitive(k):
                vals.add(v)
        return sorted((v for v in vals if len(v) >= 6), key=len, reverse=True)


_SENSITIVE_KEY_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)", re.I)


def _looks_sensitive(name: str) -> bool:
    return bool(_SENSITIVE_KEY_RE.search(name))


def scrub_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """Copy of the environment with sensitive values removed (for child processes)."""
    source = dict(os.environ if env is None else env)
    return {k: v for k, v in source.items() if not _looks_sensitive(k)}
