"""OpenAI-compatible provider (OpenAI, LM Studio, llama.cpp server, vLLM, …)."""

from __future__ import annotations

import json
from typing import Any

from ..logging_setup import redact
from .base import ChatReply, Provider, ProviderError, ToolCall
from .http import HttpJsonError, request_json


class OpenAICompatibleProvider(Provider):
    type_name = "openai_compatible"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = self.api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _convert_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "user")
            if role == "tool":
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(msg.get("tool_call_id") or msg.get("name") or "call"),
                        "content": str(msg.get("content", "")),
                    }
                )
            elif role == "assistant":
                item: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or None}
                if msg.get("tool_calls"):
                    item["tool_calls"] = [
                        {
                            "id": tc.get("id") or f"call_{i}",
                            "type": "function",
                            "function": {"name": tc["name"], "arguments": json.dumps(tc.get("arguments") or {})},
                        }
                        for i, tc in enumerate(msg["tool_calls"])
                    ]
                out.append(item)
            else:
                out.append({"role": role, "content": str(msg.get("content", ""))})
        return out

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
        if not self.api_key() and not self.is_local():
            raise ProviderError(
                f"No API key configured for provider '{self.name}'. Add {self.cfg.api_key_env or 'an API key'} in Settings → Models."
            )
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._convert_messages(messages),
            "temperature": self.model_cfg.temperature if temperature is None else float(temperature),
            "max_tokens": int(max_tokens or self.model_cfg.num_predict),
            "stream": False,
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
            payload["tool_choice"] = "auto"
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            data = request_json(
                f"{self.base_url}/chat/completions",
                method="POST",
                payload=payload,
                headers=self._headers(),
                timeout=float(timeout if timeout is not None else self.model_cfg.timeout_sec),
            )
        except HttpJsonError as exc:
            body = redact(exc.body)[:300]
            if exc.status in (401, 403):
                raise ProviderError(f"Provider '{self.name}' rejected the API key (HTTP {exc.status}). Check the key in Settings → Models.") from exc
            if exc.status == 404:
                raise ProviderError(f"Provider '{self.name}' returned 404 — check the base URL and model name. {body}") from exc
            if exc.status == 429:
                raise ProviderError(f"Provider '{self.name}' is rate limiting requests (HTTP 429). Try again shortly.") from exc
            raise ProviderError(f"Provider '{self.name}' returned HTTP {exc.status}: {body}") from exc
        except ConnectionError as exc:
            raise ProviderError(f"Could not reach provider '{self.name}' at {self.safe_label()}.") from exc

        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(f"Provider '{self.name}' returned no choices.")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        calls: list[ToolCall] = []
        for idx, tc in enumerate(message.get("tool_calls") or []):
            fn = tc.get("function") or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except json.JSONDecodeError:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            calls.append(ToolCall(id=str(tc.get("id") or f"call_{idx}"), name=str(fn.get("name") or ""), arguments=args))
        usage = data.get("usage") or {}
        return ChatReply(content=str(content), tool_calls=calls, model=str(data.get("model") or model), provider=self.name, usage=usage)

    def list_models(self) -> list[str]:
        names: list[str] = []
        try:
            data = request_json(f"{self.base_url}/models", headers=self._headers(), timeout=5)
            names = [str(m.get("id")) for m in data.get("data") or [] if m.get("id")]
        except (HttpJsonError, ConnectionError) as exc:
            if not self.cfg.models:
                raise ProviderError(f"Could not list models for '{self.name}': {exc}") from exc
        for m in self.cfg.models:
            if m not in names:
                names.append(m)
        return names

    def list_models_detailed(self) -> list[dict[str, Any]]:
        return [{"name": n, "provider": self.name} for n in self.list_models()]

    def health(self) -> tuple[bool, str]:
        if self.blocked_by_privacy():
            return False, "blocked by local-only mode"
        try:
            data = request_json(f"{self.base_url}/models", headers=self._headers(), timeout=3)
            count = len(data.get("data") or [])
            return True, f"{count} models"
        except HttpJsonError as exc:
            if exc.status in (401, 403):
                return False, "API key rejected"
            return False, f"HTTP {exc.status}"
        except ConnectionError as exc:
            return False, str(exc)
