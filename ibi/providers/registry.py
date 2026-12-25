"""Provider registry: model discovery, selection and single-model memory policy."""

from __future__ import annotations

import threading
import time
from typing import Any

from ..config import Config
from ..logging_setup import configure_redaction
from ..secrets import SecretStore
from .base import Provider, ProviderError
from .ollama import OllamaProvider
from .openai_compat import OpenAICompatibleProvider

# Models chosen for CPU-only machines with ~16 GB RAM. Sizes are approximate
# on-disk sizes of the default quantised tags.
RECOMMENDED_MODELS: list[dict[str, Any]] = [
    {
        "model": "qwen2.5:0.5b",
        "label": "Fastest",
        "ram_hint_gb": 1.0,
        "tools": True,
        "note": "Smallest option. Best for quick chat on very slow CPUs; tool use is basic.",
    },
    {
        "model": "qwen2.5:1.5b",
        "label": "Balanced (default)",
        "ram_hint_gb": 1.6,
        "tools": True,
        "note": "Good speed/quality balance on 4th–7th gen mobile i7 CPUs. Supports tool calling.",
    },
    {
        "model": "llama3.2:1b",
        "label": "Light",
        "ram_hint_gb": 1.6,
        "tools": True,
        "note": "Solid instruction following with tool support.",
    },
    {
        "model": "llama3.2:3b",
        "label": "Better quality",
        "ram_hint_gb": 3.0,
        "tools": True,
        "note": "Noticeably smarter, slower on CPU-only machines.",
    },
]
_RECOMMENDED_BY_NAME = {m["model"]: m for m in RECOMMENDED_MODELS}


class ProviderRegistry:
    def __init__(self, config: Config, secrets: SecretStore, *, cache_ttl: float = 20.0):
        self.config = config
        self.secrets = secrets
        self._lock = threading.RLock()
        self._providers: dict[str, Provider] = {}
        self._cache: dict[str, Any] | None = None
        self._cache_at = 0.0
        self._cache_ttl = cache_ttl
        self._loaded_model: str | None = None  # last model we requested from Ollama
        self.rebuild()

    # ------------------------------------------------------------------ build
    def rebuild(self) -> None:
        with self._lock:
            providers: dict[str, Provider] = {}
            for pcfg in self.config.providers:
                if not pcfg.enabled or not pcfg.name or not pcfg.base_url:
                    continue
                if pcfg.type == "openai_compatible":
                    providers[pcfg.name] = OpenAICompatibleProvider(pcfg, self.secrets, self.config.model, self.config.privacy)
                else:
                    providers[pcfg.name] = OllamaProvider(pcfg, self.secrets, self.config.model, self.config.privacy)
            if not providers:
                # Always keep a fallback Ollama entry so the app stays usable.
                from ..config import ProviderConfig

                fallback = ProviderConfig()
                providers[fallback.name] = OllamaProvider(fallback, self.secrets, self.config.model, self.config.privacy)
            self._providers = providers
            self._refresh_redaction()
            self._cache = None

    def _refresh_redaction(self) -> None:
        extra = []
        for p in self._providers.values():
            key = p.api_key()
            if key:
                extra.append(key)
        if extra:
            configure_redaction(extra)

    def providers(self) -> list[Provider]:
        return list(self._providers.values())

    def get(self, name: str) -> Provider | None:
        return self._providers.get(name)

    def provider_by_type(self, type_name: str) -> Provider | None:
        for p in self._providers.values():
            if p.type_name == type_name:
                return p
        return None

    def active(self) -> tuple[Provider, str]:
        """Return the provider and model selected in configuration (with a safe fallback)."""
        name = self.config.model.provider
        provider = self._providers.get(name)
        if provider is None:
            provider = next(iter(self._providers.values()))
        model = self.config.model.name
        if not model:
            try:
                models = provider.list_models()
                model = models[0] if models else ""
            except ProviderError:
                model = ""
        return provider, model

    # ---------------------------------------------------------------- listing
    def _collect(self) -> dict[str, Any]:
        providers_info: list[dict[str, Any]] = []
        models: list[dict[str, Any]] = []
        selected = {"provider": self.config.model.provider, "model": self.config.model.name}
        for provider in self._providers.values():
            ok, detail = provider.health()
            info: dict[str, Any] = {
                "name": provider.name,
                "type": provider.type_name,
                "endpoint": provider.safe_label(),
                "available": ok,
                "detail": detail,
                "local": provider.is_local(),
                "blocked_by_privacy": provider.blocked_by_privacy(),
                "has_api_key": bool(provider.api_key()) if provider.type_name == "openai_compatible" else None,
                "api_key_env": provider.cfg.api_key_env,
            }
            providers_info.append(info)
            if not ok:
                # Still expose statically configured models so the user can pick one.
                if provider.type_name == "openai_compatible":
                    for m in provider.cfg.models:
                        models.append({"name": m, "provider": provider.name, "available": False, "recommended": False})
                continue
            try:
                detailed = provider.list_models_detailed()
            except ProviderError as exc:
                info["error"] = str(exc)
                detailed = []
            loaded = set(provider.loaded_models())
            for m in detailed:
                name = m["name"]
                rec = _RECOMMENDED_BY_NAME.get(name)
                entry = {
                    "name": name,
                    "provider": provider.name,
                    "available": True,
                    "loaded": name in loaded,
                    "recommended": bool(rec),
                    "label": rec["label"] if rec else "",
                    "ram_hint_gb": rec["ram_hint_gb"] if rec else None,
                    "note": rec["note"] if rec else "",
                    "parameter_size": m.get("parameter_size", ""),
                    "quantization": m.get("quantization", ""),
                    "size": m.get("size"),
                    "capabilities": m.get("capabilities", []),
                }
                models.append(entry)
        # Sort: recommended first (in recommendation order), then by name.
        order = {m["model"]: i for i, m in enumerate(RECOMMENDED_MODELS)}
        models.sort(key=lambda m: (0 if m.get("recommended") else 1, order.get(m["name"], 99), m["name"]))
        return {
            "providers": providers_info,
            "models": models,
            "selected": selected,
            "recommended": RECOMMENDED_MODELS,
            "local_only": self.config.privacy.local_only,
        }

    def list_models(self, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            if not force and self._cache is not None and now - self._cache_at < self._cache_ttl:
                return self._cache
            data = self._collect()
            self._cache = data
            self._cache_at = now
            return data

    def invalidate(self) -> None:
        with self._lock:
            self._cache = None

    # -------------------------------------------------------------- selection
    def set_selection(self, provider_name: str, model: str) -> dict[str, Any]:
        provider = self._providers.get(provider_name)
        if provider is None:
            raise ValueError(f"Unknown provider '{provider_name}'.")
        model = (model or "").strip()
        if not model:
            raise ValueError("Model name is required.")
        models = self.list_models(force=True)
        names = {(m["provider"], m["name"]) for m in models.get("models", [])}
        if (provider_name, model) not in names:
            raise ValueError(f"Model '{model}' is not available from provider '{provider_name}'.")
        previous = (self.config.model.provider, self.config.model.name)
        self.config.model.provider = provider_name
        self.config.model.name = model
        # Single-model policy: unload any other model Ollama currently keeps in memory.
        if provider.type_name == "ollama":
            self._unload_other_ollama_models(keep=model)
        elif previous[0] != provider_name and previous[1]:
            old = self._providers.get(previous[0])
            if old is not None and old.type_name == "ollama":
                old.unload(previous[1])
        self._loaded_model = model
        self.invalidate()
        return {"provider": provider_name, "model": model}

    def _unload_other_ollama_models(self, keep: str | None = None) -> list[str]:
        unloaded: list[str] = []
        for provider in self._providers.values():
            if provider.type_name != "ollama":
                continue
            for loaded in provider.loaded_models():
                if keep and loaded == keep:
                    continue
                provider.unload(loaded)
                unloaded.append(loaded)
        return unloaded

    # ------------------------------------------------------------ embeddings
    def embed(self, texts: list[str], model: str, *, timeout: float = 60) -> list[list[float]]:
        ollama = self.provider_by_type("ollama")
        if ollama is None or not isinstance(ollama, OllamaProvider):
            raise ProviderError("Embeddings require an Ollama provider.")
        if ollama.blocked_by_privacy():
            raise ProviderError("Embeddings are blocked by local-only mode.")
        return ollama.embed(texts, model=model, timeout=timeout)

    def status(self) -> dict[str, Any]:
        provider, model = self.active()
        ok, detail = provider.health()
        models_ok = reachable_has_model = False
        if ok:
            try:
                models_ok = bool(provider.list_models())
                reachable_has_model = model in provider.list_models()
            except ProviderError:
                pass
        return {
            "provider": provider.name,
            "provider_type": provider.type_name,
            "endpoint": provider.safe_label(),
            "model": model,
            "llm_available": bool(ok and models_ok and reachable_has_model),
            "detail": detail if not reachable_has_model else "ready",
        }
