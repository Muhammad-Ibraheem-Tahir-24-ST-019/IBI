"""Configuration model for IBI.

The configuration lives in ``<IBI_HOME>/config.json``. Secrets (API keys) are
never stored there: providers reference an environment variable name and the
secret value is kept in ``<IBI_HOME>/.env`` or the process environment.
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import Paths, get_paths

PERMISSION_LEVELS = ("allow", "ask", "deny")
DEFAULT_PERMISSION_POLICIES: dict[str, str] = {
    "system": "allow",
    "web": "allow",
    "docs": "allow",
    "reminders": "allow",
    "files_read": "allow",
    "files_write": "ask",
    "desktop": "ask",
    "terminal": "ask",
    "browser": "ask",
    "mcp": "ask",
    "plugins": "ask",
}
DEFAULT_TOOL_CATEGORIES = tuple(DEFAULT_PERMISSION_POLICIES)

_NUMERIC_RANGES: dict[str, tuple[float, float]] = {
    "port": (1, 65535),
    "temperature": (0.0, 2.0),
    "num_ctx": (256, 32768),
    "num_predict": (32, 4096),
    "max_history_messages": (0, 100),
    "max_history_chars": (500, 100_000),
    "max_tool_steps": (0, 10),
    "max_tools_per_prompt": (0, 64),
    "timeout_sec": (1, 600),
    "max_read_bytes": (1024, 10_000_000),
    "max_write_bytes": (1024, 10_000_000),
    "max_output_chars": (200, 100_000),
    "chunk_chars": (100, 8000),
    "chunk_overlap": (0, 2000),
    "max_file_bytes": (1024, 50_000_000),
    "top_k": (1, 20),
    "tts_rate": (80, 350),
    "vad_threshold": (0.001, 0.5),
    "silence_sec": (0.2, 10.0),
    "max_record_sec": (1, 60),
    "sample_rate": (8000, 48000),
    "max_chars": (200, 100_000),
    "timeout_ms": (500, 120_000),
    "viewport_width": (320, 7680),
    "viewport_height": (240, 4320),
    "stt_cpu_threads": (1, 64),
}


class ConfigError(ValueError):
    """Raised when configuration input is invalid."""


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    open_browser: bool = True
    allow_remote: bool = False
    token: str = ""  # optional fixed token; stored in .env as IBI_API_TOKEN when set via UI


@dataclass
class ModelConfig:
    provider: str = "ollama"
    name: str = "qwen2.5:1.5b"
    temperature: float = 0.3
    num_ctx: int = 4096
    num_predict: int = 384
    keep_alive: str = "5m"
    max_history_messages: int = 8
    max_history_chars: int = 4000
    max_tool_steps: int = 3
    max_tools_per_prompt: int = 8
    timeout_sec: int = 90


@dataclass
class ProviderConfig:
    name: str = "ollama"
    type: str = "ollama"  # "ollama" | "openai_compatible"
    base_url: str = "http://127.0.0.1:11434"
    api_key_env: str = ""
    enabled: bool = True
    models: list[str] = field(default_factory=list)


@dataclass
class PrivacyConfig:
    local_only: bool = True  # when True, non-loopback LLM providers are refused


@dataclass
class PermissionsConfig:
    policies: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_PERMISSION_POLICIES))
    overrides: dict[str, str] = field(default_factory=dict)


@dataclass
class FilesConfig:
    workspace: str = ""
    max_read_bytes: int = 200_000
    max_write_bytes: int = 1_000_000


@dataclass
class TerminalConfig:
    enabled: bool = True
    timeout_sec: int = 20
    max_output_chars: int = 6000
    scrub_env: bool = True


@dataclass
class BrowserConfig:
    enabled: bool = True
    headless: bool = True
    timeout_ms: int = 15000
    viewport_width: int = 1280
    viewport_height: int = 800


@dataclass
class RagConfig:
    enabled: bool = True
    auto_context: bool = True  # inject matching passages into every chat turn
    roots: list[str] = field(default_factory=list)
    chunk_chars: int = 900
    chunk_overlap: int = 120
    max_file_bytes: int = 2_000_000
    top_k: int = 4
    embeddings: bool = False  # optional: loads an extra embedding model
    embed_model: str = "nomic-embed-text"


@dataclass
class SpeechConfig:
    enabled: bool = False
    stt_backend: str = "faster-whisper"  # "faster-whisper" | "none"
    stt_model: str = "tiny.en"
    stt_language: str = "en"
    stt_compute_type: str = "int8"
    stt_cpu_threads: int = 4
    tts_backend: str = "auto"  # "auto" | "sapi" | "piper" | "espeak-ng" | "none"
    tts_voice: str = ""
    tts_rate: int = 180
    piper_model: str = ""
    wake_words: list[str] = field(default_factory=lambda: ["ibi", "hey ibi", "hi ibi", "ok ibi"])
    vad_threshold: float = 0.02
    silence_sec: float = 1.2
    max_record_sec: int = 12
    sample_rate: int = 16000


@dataclass
class WebConfig:
    enabled: bool = True
    user_agent: str = "IBI-Assistant/0.1 (+local)"
    timeout_sec: int = 12
    max_chars: int = 5000
    allow_localhost: bool = False  # SSRF guard for web_fetch


@dataclass
class MCPServerConfig:
    name: str = ""
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    timeout_sec: int = 30


@dataclass
class PluginsConfig:
    enabled: list[str] = field(default_factory=list)
    dirs: list[str] = field(default_factory=list)


@dataclass
class UIConfig:
    theme: str = "system"  # "system" | "light" | "dark"


def _default_providers() -> list[ProviderConfig]:
    return [ProviderConfig()]


@dataclass
class Config:
    version: int = 1
    assistant_name: str = "IBI"
    server: ServerConfig = field(default_factory=ServerConfig)
    model: ModelConfig = field(default_factory=ModelConfig)
    providers: list[ProviderConfig] = field(default_factory=_default_providers)
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)
    permissions: PermissionsConfig = field(default_factory=PermissionsConfig)
    files: FilesConfig = field(default_factory=FilesConfig)
    terminal: TerminalConfig = field(default_factory=TerminalConfig)
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    rag: RagConfig = field(default_factory=RagConfig)
    speech: SpeechConfig = field(default_factory=SpeechConfig)
    web: WebConfig = field(default_factory=WebConfig)
    mcp_servers: list[MCPServerConfig] = field(default_factory=list)
    plugins: PluginsConfig = field(default_factory=PluginsConfig)
    ui: UIConfig = field(default_factory=UIConfig)

    # ------------------------------------------------------------------ helpers
    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    def normalize(self, paths: Paths) -> Config:
        """Fill runtime defaults and drop invalid entries. Mutates and returns self."""
        if not self.files.workspace:
            self.files.workspace = str(paths.workspace)
        self.files.workspace = str(Path(self.files.workspace).expanduser())
        if not self.rag.roots:
            self.rag.roots = [str(paths.docs_dir)]
        self.rag.roots = [str(Path(r).expanduser()) for r in self.rag.roots if str(r).strip()]
        for key in DEFAULT_PERMISSION_POLICIES:
            self.permissions.policies.setdefault(key, DEFAULT_PERMISSION_POLICIES[key])
        for key, value in list(self.permissions.policies.items()):
            if value not in PERMISSION_LEVELS:
                self.permissions.policies[key] = "ask"
        self.permissions.overrides = {
            k: v for k, v in self.permissions.overrides.items() if v in PERMISSION_LEVELS
        }
        for key in DEFAULT_TOOL_CATEGORIES:
            if self.permissions.policies.get(key) not in PERMISSION_LEVELS:
                self.permissions.policies[key] = DEFAULT_PERMISSION_POLICIES[key]
        if self.ui.theme not in ("system", "light", "dark"):
            self.ui.theme = "system"
        self.providers = [p for p in self.providers if p.name and p.type in ("ollama", "openai_compatible")]
        if not self.providers:
            self.providers = _default_providers()
        if not any(p.name == self.model.provider for p in self.providers):
            self.model.provider = self.providers[0].name
        if self.speech.tts_backend not in ("auto", "sapi", "piper", "espeak-ng", "none"):
            self.speech.tts_backend = "auto"
        if self.speech.stt_backend not in ("faster-whisper", "none"):
            self.speech.stt_backend = "faster-whisper"
        return self

    def sanitized(self) -> dict[str, Any]:
        """Return JSON-safe settings without secrets or tokens."""
        data = self.to_dict()
        token_set = bool(self.server.token) or bool(os.environ.get("IBI_API_TOKEN", "").strip())
        data["server"] = {k: v for k, v in data["server"].items() if k != "token"}
        data["server"]["has_token"] = token_set
        return data

    def save(self, path: str | os.PathLike[str] | None = None, paths: Paths | None = None) -> None:
        paths = paths or get_paths()
        target = Path(path) if path else paths.config_file
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix="config-", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    # ------------------------------------------------------------- patch/update
    def apply_patch(self, patch: dict[str, Any]) -> Config:
        """Validate and apply a partial settings update. Raises ConfigError on bad input."""
        if not isinstance(patch, dict):
            raise ConfigError("settings patch must be a JSON object")
        _merge_into(self, patch, prefix="")
        return self


# --------------------------------------------------------------------- merging
def _type_name(tp: Any) -> str:
    return getattr(tp, "__name__", str(tp))


def _coerce_primitive(value: Any, current: Any, name: str) -> Any:
    if isinstance(current, bool):
        if not isinstance(value, bool):
            raise ConfigError(f"'{name}' must be true or false")
        return value
    if isinstance(current, int):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"'{name}' must be a number")
        if not float(value).is_integer():
            raise ConfigError(f"'{name}' must be an integer")
        value = int(value)
        if name in _NUMERIC_RANGES:
            lo, hi = _NUMERIC_RANGES[name]
            if not lo <= value <= hi:
                raise ConfigError(f"'{name}' must be between {lo} and {hi}")
        return value
    if isinstance(current, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"'{name}' must be a number")
        value = float(value)
        if name in _NUMERIC_RANGES:
            lo, hi = _NUMERIC_RANGES[name]
            if not lo <= value <= hi:
                raise ConfigError(f"'{name}' must be between {lo} and {hi}")
        return value
    if isinstance(current, str):
        if not isinstance(value, str):
            raise ConfigError(f"'{name}' must be text")
        if len(value) > 4000:
            raise ConfigError(f"'{name}' is too long")
        return value
    raise ConfigError(f"'{name}' has unsupported type {_type_name(type(current))}")


_TYPED_LISTS: dict[str, Any] = {
    "mcp_servers": MCPServerConfig,
    "providers": ProviderConfig,
}


def _merge_list(current: list[Any], value: Any, name: str, item_type: Any = None) -> list[Any]:
    if not isinstance(value, list):
        raise ConfigError(f"'{name}' must be a list")
    if len(value) > 200:
        raise ConfigError(f"'{name}' has too many items")
    key = name.rsplit(".", 1)[-1]
    if item_type is None and key in _TYPED_LISTS:
        item_type = _TYPED_LISTS[key]
    template = current[0] if current else (item_type() if item_type is not None else None)
    if template is None:
        # Untyped empty list: accept primitives only.
        out: list[Any] = []
        for item in value:
            if isinstance(item, (str, int, float, bool)):
                out.append(item)
            elif isinstance(item, dict):
                out.append({str(k): v for k, v in item.items() if isinstance(v, (str, int, float, bool))})
            else:
                raise ConfigError(f"'{name}' items must be simple values")
        return out
    if dataclasses.is_dataclass(template):
        out = []
        for item in value:
            if not isinstance(item, dict):
                raise ConfigError(f"'{name}' items must be objects")
            obj = dataclasses.replace(template)
            _merge_into(obj, item, prefix=f"{name}[]")
            out.append(obj)
        return out
    if isinstance(template, dict):
        out = []
        for item in value:
            if not isinstance(item, dict):
                raise ConfigError(f"'{name}' items must be objects")
            out.append({str(k): (v if isinstance(v, (str, int, float, bool)) else str(v)) for k, v in item.items()})
        return out
    out = []
    for item in value:
        if not isinstance(item, type(template)) or (isinstance(template, bool) and not isinstance(item, bool)):
            raise ConfigError(f"'{name}' items must be {_type_name(type(template))}")
        out.append(item)
    return out


def _merge_into(obj: Any, patch: dict[str, Any], prefix: str) -> None:
    if not dataclasses.is_dataclass(obj):
        raise ConfigError(f"'{prefix}' is not a settings section")
    fields = {f.name: f for f in dataclasses.fields(obj)}
    for key, value in patch.items():
        if key not in fields:
            raise ConfigError(f"unknown setting '{prefix}{key}'")
        if key in ("version", "assistant_name"):
            raise ConfigError(f"'{key}' cannot be changed at runtime")
        current = getattr(obj, key)
        full = f"{prefix}{key}"
        if dataclasses.is_dataclass(current):
            if not isinstance(value, dict):
                raise ConfigError(f"'{full}' must be an object")
            _merge_into(current, value, prefix=f"{full}.")
        elif isinstance(current, dict):
            if not isinstance(value, dict):
                raise ConfigError(f"'{full}' must be an object")
            merged: dict[str, Any] = {}
            for k, v in value.items():
                if not isinstance(k, str) or len(k) > 80:
                    raise ConfigError(f"'{full}' has an invalid key")
                if k in ("policies",) or full.endswith("policies") or full.endswith("overrides"):
                    if v not in PERMISSION_LEVELS:
                        raise ConfigError(f"'{full}.{k}' must be one of {PERMISSION_LEVELS}")
                    merged[k] = v
                elif full.endswith("env"):
                    if not isinstance(v, str):
                        raise ConfigError(f"'{full}.{k}' must be text")
                    merged[k] = v
                else:
                    if not isinstance(v, (str, int, float, bool)):
                        raise ConfigError(f"'{full}.{k}' must be a simple value")
                    merged[k] = v
            setattr(obj, key, merged)
        elif isinstance(current, list):
            setattr(obj, key, _merge_list(current, value, full))
        else:
            coerced = _coerce_primitive(value, current, key)
            setattr(obj, key, coerced)


# ----------------------------------------------------------------------- load
def _env_bool(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _apply_env_overrides(cfg: Config) -> None:
    if os.environ.get("IBI_MODEL", "").strip():
        cfg.model.name = os.environ["IBI_MODEL"].strip()
    if os.environ.get("IBI_PROVIDER", "").strip():
        cfg.model.provider = os.environ["IBI_PROVIDER"].strip()
    if os.environ.get("IBI_HOST", "").strip():
        cfg.server.host = os.environ["IBI_HOST"].strip()
    port = os.environ.get("IBI_PORT", "").strip()
    if port.isdigit():
        cfg.server.port = int(port)
    local_only = _env_bool("IBI_LOCAL_ONLY")
    if local_only is not None:
        cfg.privacy.local_only = local_only
    theme = os.environ.get("IBI_THEME", "").strip()
    if theme in ("system", "light", "dark"):
        cfg.ui.theme = theme
    if os.environ.get("IBI_WORKSPACE", "").strip():
        cfg.files.workspace = os.environ["IBI_WORKSPACE"].strip()
    for env_name, target in (
        ("IBI_NUM_CTX", "num_ctx"),
        ("IBI_NUM_PREDICT", "num_predict"),
        ("IBI_TIMEOUT_SEC", "timeout_sec"),
    ):
        raw = os.environ.get(env_name, "").strip()
        if raw.isdigit():
            setattr(cfg.model, target, int(raw))
    if os.environ.get("IBI_KEEP_ALIVE", "").strip():
        cfg.model.keep_alive = os.environ["IBI_KEEP_ALIVE"].strip()
    if os.environ.get("IBI_TTS_BACKEND", "").strip():
        cfg.speech.tts_backend = os.environ["IBI_TTS_BACKEND"].strip()
    if os.environ.get("IBI_STT_MODEL", "").strip():
        cfg.speech.stt_model = os.environ["IBI_STT_MODEL"].strip()
    if os.environ.get("IBI_PIPER_MODEL", "").strip():
        cfg.speech.piper_model = os.environ["IBI_PIPER_MODEL"].strip()
    if _env_bool("IBI_OPEN_BROWSER") is not None:
        cfg.server.open_browser = bool(_env_bool("IBI_OPEN_BROWSER"))


def load_config(
    paths: Paths | None = None,
    *,
    overrides: dict[str, Any] | None = None,
    apply_env: bool = True,
) -> Config:
    """Load config.json (if present) on top of defaults, then apply env overrides."""
    paths = paths or get_paths()
    cfg = Config()
    cfg.normalize(paths)
    if paths.config_file.exists():
        try:
            raw = json.loads(paths.config_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Could not read {paths.config_file}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError("config.json must contain a JSON object")
        # Persisted config may contain values written by older versions; be tolerant.
        for key, value in raw.items():
            if key in ("version", "assistant_name"):
                continue
            try:
                _merge_into(cfg, {key: value}, prefix="")
            except ConfigError:
                # Fall back to coercing per-field where possible.
                _tolerant_merge(cfg, key, value)
    if overrides:
        cfg.apply_patch(overrides)
    cfg.normalize(paths)
    if apply_env:
        _apply_env_overrides(cfg)
    return cfg


def _tolerant_merge(cfg: Config, key: str, value: Any) -> None:
    if not hasattr(cfg, key):
        return
    current = getattr(cfg, key)
    if dataclasses.is_dataclass(current) and isinstance(value, dict):
        for sub_key, sub_value in value.items():
            if hasattr(current, sub_key):
                try:
                    _merge_into(current, {sub_key: sub_value}, prefix="")
                except ConfigError:
                    pass
    elif isinstance(current, list) and isinstance(value, list):
        try:
            setattr(cfg, key, _merge_list(current, value, key))
        except ConfigError:
            pass
    elif isinstance(current, type(value)) and not isinstance(current, (list, dict)):
        setattr(cfg, key, value)


__all__ = [
    "DEFAULT_PERMISSION_POLICIES",
    "DEFAULT_TOOL_CATEGORIES",
    "PERMISSION_LEVELS",
    "Config",
    "ConfigError",
    "load_config",
]

# Keep typing import referenced for documentation tooling.
_ = typing
