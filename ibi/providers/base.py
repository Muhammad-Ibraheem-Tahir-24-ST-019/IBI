"""Provider abstractions shared by Ollama and OpenAI-compatible backends."""

from __future__ import annotations

import abc
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from ..config import ModelConfig, PrivacyConfig, ProviderConfig
from ..secrets import SecretStore
from .http import host_of


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ChatReply:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = ""
    provider: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


class ProviderError(RuntimeError):
    """A provider failure with a message suitable for showing to the user."""


LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}  # nosec B104  # noqa: S104 - comparison set, not a bind


def is_loopback_url(url: str) -> bool:
    host = host_of(url)
    return host in LOOPBACK_HOSTS or host.startswith("127.")


class Provider(abc.ABC):
    type_name = "base"

    def __init__(
        self,
        cfg: ProviderConfig,
        secrets: SecretStore,
        model_cfg: ModelConfig,
        privacy: PrivacyConfig,
    ):
        self.cfg = cfg
        self.secrets = secrets
        self.model_cfg = model_cfg
        self.privacy = privacy
        self.name = cfg.name
        self.base_url = (cfg.base_url or "").rstrip("/")

    def is_local(self) -> bool:
        return is_loopback_url(self.base_url)

    def blocked_by_privacy(self) -> bool:
        return bool(self.privacy.local_only and not self.is_local())

    def api_key(self) -> str:
        return self.secrets.get(self.cfg.api_key_env) if self.cfg.api_key_env else ""

    @abc.abstractmethod
    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        tools: list[dict[str, Any]] | None = None,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
    ) -> ChatReply:
        ...

    @abc.abstractmethod
    def list_models(self) -> list[str]:
        ...

    def list_models_detailed(self) -> list[dict[str, Any]]:
        return [{"name": m, "provider": self.name} for m in self.list_models()]

    @abc.abstractmethod
    def health(self) -> tuple[bool, str]:
        ...

    def unload(self, model: str) -> None:
        """Best-effort unload of a model from memory."""
        return None

    def loaded_models(self) -> list[str]:
        return []

    def endpoint(self) -> str:
        return self.base_url

    def safe_label(self) -> str:
        parsed = urllib.parse.urlparse(self.base_url)
        return f"{parsed.scheme}://{parsed.netloc}"
