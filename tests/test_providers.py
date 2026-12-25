"""Model providers: Ollama and OpenAI-compatible backends plus the registry's single-model policy."""

from __future__ import annotations

import pytest

from ibi.config import Config, ProviderConfig
from ibi.providers import ChatReply, OllamaProvider, OpenAICompatibleProvider, ProviderError
from ibi.providers.registry import RECOMMENDED_MODELS, ProviderRegistry
from ibi.secrets import SecretStore


def _registry(paths, providers, *, local_only=True, model_provider="ollama", model_name="qwen2.5:1.5b"):
    cfg = Config()
    cfg.providers = providers
    cfg.model.provider = model_provider
    cfg.model.name = model_name
    cfg.privacy.local_only = local_only
    cfg.model.timeout_sec = 5
    return ProviderRegistry(cfg, SecretStore(paths.env_file))


# --------------------------------------------------------------------------
# Ollama
# --------------------------------------------------------------------------
def test_ollama_chat_text(paths, fake_ollama):
    fake_ollama.chat_replies.append({"model": "qwen2.5:1.5b", "message": {"role": "assistant", "content": " Hello there "}, "eval_count": 4})
    provider = OllamaProvider(ProviderConfig(base_url=fake_ollama.url), SecretStore(paths.env_file), Config().model, Config().privacy)
    reply = provider.chat([{"role": "user", "content": "hi"}], model="qwen2.5:1.5b", temperature=0.1, max_tokens=64)
    assert isinstance(reply, ChatReply)
    assert reply.content == "Hello there"
    assert reply.tool_calls == []
    assert reply.model == "qwen2.5:1.5b"
    assert reply.usage == {"eval_count": 4}
    request = fake_ollama.requests[-1]
    assert request["path"] == "/api/chat"
    payload = request["payload"]
    assert payload["stream"] is False
    assert payload["model"] == "qwen2.5:1.5b"
    assert payload["options"]["num_ctx"] == 4096
    assert payload["options"]["temperature"] == 0.1
    assert payload["options"]["num_predict"] == 64
    assert payload["keep_alive"] == "5m"
    assert "tools" not in payload and "format" not in payload


def test_ollama_chat_tool_calls_and_message_conversion(paths, fake_ollama):
    fake_ollama.chat_replies.append(
        {
            "model": "qwen2.5:1.5b",
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "call_a", "function": {"name": "time_now", "arguments": {"tz": "UTC"}}},
                    {"function": {"name": "files_read", "arguments": '{"path": "a.txt"}'}},
                    {"function": {"name": "broken", "arguments": "{not json"}},
                ],
            },
        }
    )
    provider = OllamaProvider(ProviderConfig(base_url=fake_ollama.url), SecretStore(paths.env_file), Config().model, Config().privacy)
    tools = [{"name": "time_now", "description": "clock", "parameters": {"type": "object", "properties": {}}}]
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "what time"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "time_now", "arguments": {}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "time_now", "content": "12:00"},
    ]
    reply = provider.chat(messages, model="qwen2.5:1.5b", tools=tools)
    assert [c.name for c in reply.tool_calls] == ["time_now", "files_read", "broken"]
    assert reply.tool_calls[0].id == "call_a" and reply.tool_calls[0].arguments == {"tz": "UTC"}
    assert reply.tool_calls[1].arguments == {"path": "a.txt"}
    assert reply.tool_calls[2].arguments == {}
    assert [c.id for c in reply.tool_calls][1].startswith("call_")
    payload = fake_ollama.requests[-1]["payload"]
    assert payload["tools"][0]["type"] == "function"
    assert payload["tools"][0]["function"]["name"] == "time_now"
    sent = payload["messages"]
    assert sent[2]["tool_calls"] == [{"function": {"name": "time_now", "arguments": {}}}]
    assert sent[3] == {"role": "tool", "content": "12:00", "tool_name": "time_now"}


def test_ollama_json_mode(paths, fake_ollama):
    provider = OllamaProvider(ProviderConfig(base_url=fake_ollama.url), SecretStore(paths.env_file), Config().model, Config().privacy)
    provider.chat([{"role": "user", "content": "json please"}], model="qwen2.5:1.5b", json_mode=True)
    assert fake_ollama.requests[-1]["payload"]["format"] == "json"


def test_ollama_error_messages(paths, fake_ollama):
    provider = OllamaProvider(ProviderConfig(base_url=fake_ollama.url), SecretStore(paths.env_file), Config().model, Config().privacy)
    fake_ollama.chat_replies.append((404, {"error": "model 'nope' not found"}))
    with pytest.raises(ProviderError) as exc:
        provider.chat([{"role": "user", "content": "hi"}], model="nope")
    assert "ollama pull nope" in str(exc.value)

    fake_ollama.chat_replies.append((500, {"error": "kaboom"}))
    with pytest.raises(ProviderError) as exc:
        provider.chat([{"role": "user", "content": "hi"}], model="qwen2.5:1.5b")
    assert "HTTP 500" in str(exc.value)

    dead = OllamaProvider(ProviderConfig(base_url="http://127.0.0.1:9"), SecretStore(paths.env_file), Config().model, Config().privacy)
    with pytest.raises(ProviderError) as exc:
        dead.chat([{"role": "user", "content": "hi"}], model="qwen2.5:1.5b")
    assert "Could not reach Ollama" in str(exc.value)
    ok, detail = dead.health()
    assert ok is False and detail


def test_ollama_discovery_and_health(paths, fake_ollama):
    provider = OllamaProvider(ProviderConfig(base_url=fake_ollama.url), SecretStore(paths.env_file), Config().model, Config().privacy)
    assert provider.health() == (True, "Ollama 0.0.0-fake")
    detailed = provider.list_models_detailed()
    assert [m["name"] for m in detailed] == ["llama3.2:1b", "qwen2.5:0.5b", "qwen2.5:1.5b"]
    assert detailed[0]["parameter_size"] == "1.5B"
    assert provider.loaded_models() == ["qwen2.5:1.5b"]
    provider.unload("qwen2.5:1.5b")
    unload = fake_ollama.requests[-1]
    assert unload["path"] == "/api/generate"
    assert unload["payload"] == {"model": "qwen2.5:1.5b", "keep_alive": 0}
    provider.unload("")  # no-op


def test_ollama_privacy_blocks_remote_provider(paths):
    cfg = Config()
    provider = OllamaProvider(ProviderConfig(base_url="http://192.0.2.10:11434"), SecretStore(paths.env_file), cfg.model, cfg.privacy)
    assert provider.is_local() is False
    assert provider.blocked_by_privacy() is True
    with pytest.raises(ProviderError) as exc:
        provider.chat([{"role": "user", "content": "hi"}], model="x")
    assert "Local-only mode" in str(exc.value)
    ok, detail = provider.health()
    assert ok is False and "local-only" in detail


# --------------------------------------------------------------------------
# OpenAI-compatible
# --------------------------------------------------------------------------
def test_openai_compatible_chat_and_auth(paths, fake_openai):
    fake_openai.required_key = "sk-test-key-123456"
    cfg = Config()
    pcfg = ProviderConfig(name="openai", type="openai_compatible", base_url=fake_openai.url, api_key_env="OPENAI_API_KEY", models=["gpt-test"])
    store = SecretStore(paths.env_file)
    provider = OpenAICompatibleProvider(pcfg, store, cfg.model, cfg.privacy)

    # Without a key the server rejects the call and we surface a helpful message.
    with pytest.raises(ProviderError) as exc:
        provider.chat([{"role": "user", "content": "hi"}], model="gpt-test")
    assert "rejected the API key" in str(exc.value)

    store.set("OPENAI_API_KEY", "sk-test-key-123456")
    try:
        fake_openai.chat_replies.append(
            {
                "model": "gpt-test",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{"id": "call_1", "function": {"name": "time_now", "arguments": '{"tz": "UTC"}'}}],
                        }
                    }
                ],
                "usage": {"total_tokens": 9},
            }
        )
        reply = provider.chat(
            [{"role": "user", "content": "time?"}, {"role": "assistant", "content": "", "tool_calls": [{"id": "c0", "name": "t", "arguments": {}}]}, {"role": "tool", "tool_call_id": "c0", "content": "ok"}],
            model="gpt-test",
            tools=[{"name": "time_now", "description": "clock", "parameters": {"type": "object", "properties": {}}}],
        )
        assert reply.tool_calls[0].name == "time_now"
        assert reply.tool_calls[0].arguments == {"tz": "UTC"}
        assert reply.usage == {"total_tokens": 9}
        record = fake_openai.requests[-1]
        assert record["headers"]["authorization"] == "Bearer sk-test-key-123456"
        assert record["payload"]["tool_choice"] == "auto"
        assert record["payload"]["messages"][1]["tool_calls"][0]["function"]["arguments"] == "{}"
        assert record["payload"]["messages"][2] == {"role": "tool", "tool_call_id": "c0", "content": "ok"}

        default_reply = provider.chat([{"role": "user", "content": "ping"}], model="gpt-test", json_mode=True)
        assert default_reply.content == "openai-echo: ping"
        assert fake_openai.requests[-1]["payload"]["response_format"] == {"type": "json_object"}
    finally:
        store.delete("OPENAI_API_KEY")
        import os

        os.environ.pop("OPENAI_API_KEY", None)


def test_openai_compatible_models_health_and_errors(paths, fake_openai):
    cfg = Config()
    pcfg = ProviderConfig(name="openai", type="openai_compatible", base_url=fake_openai.url, models=["gpt-extra"])
    provider = OpenAICompatibleProvider(pcfg, SecretStore(paths.env_file), cfg.model, cfg.privacy)
    # Loopback endpoint does not need an API key.
    assert provider.list_models() == ["gpt-test", "gpt-mini", "gpt-extra"]
    assert provider.health() == (True, "2 models")

    fake_openai.chat_replies.append((429, {"error": "slow down"}))
    with pytest.raises(ProviderError) as exc:
        provider.chat([{"role": "user", "content": "hi"}], model="gpt-test")
    assert "rate limiting" in str(exc.value)
    fake_openai.chat_replies.append((404, {"error": "no model"}))
    with pytest.raises(ProviderError) as exc:
        provider.chat([{"role": "user", "content": "hi"}], model="gpt-test")
    assert "404" in str(exc.value)
    fake_openai.chat_replies.append((500, {"error": "oops"}))
    with pytest.raises(ProviderError) as exc:
        provider.chat([{"role": "user", "content": "hi"}], model="gpt-test")
    assert "HTTP 500" in str(exc.value)

    dead = OpenAICompatibleProvider(
        ProviderConfig(name="openai", type="openai_compatible", base_url="http://127.0.0.1:9/v1"), SecretStore(paths.env_file), cfg.model, cfg.privacy
    )
    with pytest.raises(ProviderError) as exc:
        dead.chat([{"role": "user", "content": "hi"}], model="m")
    assert "Could not reach provider" in str(exc.value)

    remote = OpenAICompatibleProvider(
        ProviderConfig(name="openai", type="openai_compatible", base_url="https://api.example.invalid/v1", api_key_env="OPENAI_API_KEY"),
        SecretStore(paths.env_file),
        cfg.model,
        cfg.privacy,
    )
    with pytest.raises(ProviderError) as exc:
        remote.chat([{"role": "user", "content": "hi"}], model="m")
    assert "Local-only mode" in str(exc.value)

    cfg.privacy.local_only = False
    remote2 = OpenAICompatibleProvider(
        ProviderConfig(name="openai", type="openai_compatible", base_url="https://api.example.invalid/v1", api_key_env="OPENAI_API_KEY"),
        SecretStore(paths.env_file),
        cfg.model,
        cfg.privacy,
    )
    with pytest.raises(ProviderError) as exc:
        remote2.chat([{"role": "user", "content": "hi"}], model="m")
    assert "No API key configured" in str(exc.value)
    ok, _detail = remote.health()
    assert ok is False


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------
def test_registry_lists_and_recommends(paths, fake_ollama):
    registry = _registry(paths, [ProviderConfig(base_url=fake_ollama.url)])
    listing = registry.list_models(force=True)
    assert listing["selected"] == {"provider": "ollama", "model": "qwen2.5:1.5b"}
    assert listing["local_only"] is True
    assert [m["model"] for m in listing["recommended"]] == [m["model"] for m in RECOMMENDED_MODELS]
    names = [m["name"] for m in listing["models"]]
    assert names[:2] == ["qwen2.5:0.5b", "qwen2.5:1.5b"]  # recommended models sorted first
    assert names == ["qwen2.5:0.5b", "qwen2.5:1.5b", "llama3.2:1b"] or set(names) == {"qwen2.5:0.5b", "qwen2.5:1.5b", "llama3.2:1b"}
    qwen = next(m for m in listing["models"] if m["name"] == "qwen2.5:1.5b")
    assert qwen["recommended"] is True and qwen["loaded"] is True and qwen["available"] is True
    assert qwen["parameter_size"] == "1.5B" and qwen["ram_hint_gb"] == 1.6
    provider_info = listing["providers"][0]
    assert provider_info["name"] == "ollama" and provider_info["available"] is True and provider_info["local"] is True

    status = registry.status()
    assert status["provider"] == "ollama"
    assert status["model"] == "qwen2.5:1.5b"
    assert status["llm_available"] is True
    assert status["detail"] == "ready"

    # Caching: without force the fake server is not contacted again.
    before = len([r for r in fake_ollama.requests if r["path"] == "/api/tags"])
    registry.list_models()
    assert len([r for r in fake_ollama.requests if r["path"] == "/api/tags"]) == before
    registry.invalidate()
    registry.list_models()
    assert len([r for r in fake_ollama.requests if r["path"] == "/api/tags"]) == before + 1


def test_registry_set_selection_enforces_single_model_memory(paths, fake_ollama):
    fake_ollama.loaded = ["qwen2.5:0.5b", "llama3.2:1b", "qwen2.5:1.5b"]
    registry = _registry(paths, [ProviderConfig(base_url=fake_ollama.url)])
    selected = registry.set_selection("ollama", "qwen2.5:0.5b")
    assert selected == {"provider": "ollama", "model": "qwen2.5:0.5b"}
    assert registry.config.model.name == "qwen2.5:0.5b"
    unloaded = [r["payload"]["model"] for r in fake_ollama.requests if r["path"] == "/api/generate"]
    assert sorted(unloaded) == ["llama3.2:1b", "qwen2.5:1.5b"]
    assert all(r["payload"]["keep_alive"] == 0 for r in fake_ollama.requests if r["path"] == "/api/generate")

    with pytest.raises(ValueError):
        registry.set_selection("ollama", "does-not-exist")
    with pytest.raises(ValueError):
        registry.set_selection("ollama", "  ")
    with pytest.raises(ValueError):
        registry.set_selection("missing-provider", "qwen2.5:0.5b")


def test_registry_switching_from_ollama_to_cloud_unloads_local(paths, fake_ollama, fake_openai):
    fake_ollama.loaded = ["qwen2.5:1.5b"]
    providers = [
        ProviderConfig(base_url=fake_ollama.url),
        ProviderConfig(name="openai", type="openai_compatible", base_url=fake_openai.url, api_key_env="OPENAI_API_KEY"),
    ]
    registry = _registry(paths, providers)
    listing = registry.list_models(force=True)
    openai_models = [m["name"] for m in listing["models"] if m["provider"] == "openai"]
    assert set(openai_models) == {"gpt-test", "gpt-mini"}

    registry.set_selection("openai", "gpt-test")
    assert registry.config.model.provider == "openai"
    assert registry.config.model.name == "gpt-test"
    unloaded = [r["payload"]["model"] for r in fake_ollama.requests if r["path"] == "/api/generate"]
    assert unloaded == ["qwen2.5:1.5b"]
    provider, model = registry.active()
    assert provider.name == "openai" and model == "gpt-test"
    status = registry.status()
    assert status["provider"] == "openai" and status["llm_available"] is True


def test_registry_handles_unreachable_provider(paths):
    registry = _registry(paths, [ProviderConfig(base_url="http://127.0.0.1:9")])
    listing = registry.list_models(force=True)
    assert listing["models"] == []
    assert listing["providers"][0]["available"] is False
    status = registry.status()
    assert status["llm_available"] is False
    provider, model = registry.active()
    assert provider.name == "ollama" and model == "qwen2.5:1.5b"
