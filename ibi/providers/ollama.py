"""Ollama provider (local inference through ``/api/chat``)."""

from __future__ import annotations

from typing import Any

from ..logging_setup import redact
from .base import ChatReply, Provider, ProviderError, ToolCall
from .http import HttpJsonError, request_json


class OllamaProvider(Provider):
    type_name = "ollama"

    # ---------------------------------------------------------------- helpers
    def _timeout(self, timeout: float | None = None) -> float:
        return float(timeout if timeout is not None else self.model_cfg.timeout_sec)

    def _convert_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "user")
            if role == "tool":
                out.append(
                    {
                        "role": "tool",
                        "content": str(msg.get("content", "")),
                        "tool_name": msg.get("name", ""),
                    }
                )
            elif role == "assistant" and msg.get("tool_calls"):
                out.append(
                    {
                        "role": "assistant",
                        "content": str(msg.get("content", "") or ""),
                        "tool_calls": [
                            {"function": {"name": tc["name"], "arguments": tc.get("arguments") or {}}}
                            for tc in msg["tool_calls"]
                        ],
                    }
                )
            else:
                out.append({"role": role, "content": str(msg.get("content", ""))})
        return out

    # -------------------------------------------------------------------- API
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
        if self.blocked_by_privacy():
            raise ProviderError(
                f"Provider '{self.name}' points to a non-local address and is blocked because "
                "'Local-only mode' is enabled in Settings → Privacy."
            )
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._convert_messages(messages),
            "stream": False,
            "keep_alive": self.model_cfg.keep_alive,
            "options": {
                "temperature": self.model_cfg.temperature if temperature is None else float(temperature),
                "num_ctx": int(self.model_cfg.num_ctx),
                "num_predict": int(max_tokens or self.model_cfg.num_predict),
            },
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                    },
                }
                for t in tools
            ]
        elif json_mode:
            payload["format"] = "json"

        try:
            data = request_json(f"{self.base_url}/api/chat", method="POST", payload=payload, timeout=self._timeout(timeout))
        except HttpJsonError as exc:
            body = redact(exc.body)[:300]
            if exc.status == 404:
                raise ProviderError(
                    f"Model '{model}' was not found in Ollama. Run: ollama pull {model}"
                ) from exc
            if exc.status == 401:
                raise ProviderError("Ollama rejected the request (unauthorized). Check your Ollama configuration.") from exc
            raise ProviderError(f"Ollama returned HTTP {exc.status}: {body}") from exc
        except ConnectionError as exc:
            raise ProviderError(
                f"Could not reach Ollama at {self.safe_label()}. Make sure Ollama is installed and running "
                "(start it with `ollama serve`)."
            ) from exc

        message = data.get("message") or {}
        content = str(message.get("content") or "")
        calls: list[ToolCall] = []
        for idx, tc in enumerate(message.get("tool_calls") or []):
            fn = tc.get("function") or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    import json

                    args = json.loads(args) if args.strip() else {}
                except Exception:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            calls.append(ToolCall(id=str(tc.get("id") or f"call_{idx}"), name=str(fn.get("name") or ""), arguments=args))
        usage = {
            k: data.get(k)
            for k in ("total_duration", "load_duration", "prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration")
            if data.get(k) is not None
        }
        return ChatReply(content=content.strip() if not calls else content, tool_calls=calls, model=str(data.get("model") or model), provider=self.name, usage=usage)

    def list_models_detailed(self) -> list[dict[str, Any]]:
        try:
            data = request_json(f"{self.base_url}/api/tags", timeout=3)
        except (HttpJsonError, ConnectionError) as exc:
            raise ProviderError(f"Could not list Ollama models: {exc}") from exc
        out = []
        for m in data.get("models") or []:
            details = m.get("details") or {}
            out.append(
                {
                    "name": m.get("name") or m.get("model") or "",
                    "provider": self.name,
                    "size": m.get("size"),
                    "parameter_size": details.get("parameter_size", ""),
                    "quantization": details.get("quantization_level", ""),
                    "family": details.get("family", ""),
                    "capabilities": m.get("capabilities") or [],
                }
            )
        return sorted(out, key=lambda x: x["name"])

    def list_models(self) -> list[str]:
        return [m["name"] for m in self.list_models_detailed()]

    def health(self) -> tuple[bool, str]:
        if self.blocked_by_privacy():
            return False, "blocked by local-only mode"
        try:
            data = request_json(f"{self.base_url}/api/version", timeout=2)
            return True, f"Ollama {data.get('version', '')}".strip()
        except (HttpJsonError, ConnectionError) as exc:
            return False, str(exc)

    def loaded_models(self) -> list[str]:
        try:
            data = request_json(f"{self.base_url}/api/ps", timeout=3)
        except (HttpJsonError, ConnectionError):
            return []
        return [str(m.get("name") or m.get("model") or "") for m in data.get("models") or []]

    def unload(self, model: str) -> None:
        if not model:
            return
        try:
            request_json(
                f"{self.base_url}/api/generate",
                method="POST",
                payload={"model": model, "keep_alive": 0},
                timeout=8,
            )
        except (HttpJsonError, ConnectionError):
            pass

    def embed(self, texts: list[str], *, model: str, timeout: float = 60) -> list[list[float]]:
        """Generate embeddings via ``/api/embed`` (used only when RAG embeddings are enabled)."""
        try:
            data = request_json(
                f"{self.base_url}/api/embed",
                method="POST",
                payload={"model": model, "input": texts, "keep_alive": self.model_cfg.keep_alive},
                timeout=timeout,
            )
        except (HttpJsonError, ConnectionError) as exc:
            raise ProviderError(f"Embedding request failed: {exc}") from exc
        vectors = data.get("embeddings") or []
        if len(vectors) != len(texts):
            raise ProviderError("Embedding provider returned an unexpected number of vectors.")
        return [[float(x) for x in v] for v in vectors]
