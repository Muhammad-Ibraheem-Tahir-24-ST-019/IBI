"""Configuration model: defaults, patching, coercion, persistence and environment overrides."""

from __future__ import annotations

import json

import pytest

from ibi.config import DEFAULT_PERMISSION_POLICIES, Config, ConfigError, load_config


def test_defaults_are_local_first():
    cfg = Config()
    assert cfg.assistant_name == "IBI"
    assert cfg.server.host == "127.0.0.1"
    assert cfg.server.port == 8765
    assert cfg.model.provider == "ollama"
    assert cfg.model.name == "qwen2.5:1.5b"
    assert cfg.model.num_ctx <= 4096
    assert cfg.privacy.local_only is True
    assert cfg.permissions.policies == DEFAULT_PERMISSION_POLICIES
    for category in ("files_write", "desktop", "terminal", "browser", "mcp", "plugins"):
        assert cfg.permissions.policies[category] == "ask"
    for category in ("files_read", "docs", "reminders", "web", "system"):
        assert cfg.permissions.policies[category] == "allow"
    assert cfg.browser.headless is True
    assert cfg.rag.embeddings is False


def test_normalize_fills_runtime_defaults(paths):
    cfg = Config()
    cfg.normalize(paths)
    assert cfg.files.workspace == str(paths.workspace)
    assert cfg.rag.roots == [str(paths.docs_dir)]
    cfg.permissions.policies["terminal"] = "sometimes"
    cfg.permissions.overrides = {"terminal_run": "allow", "bad": "nope"}
    cfg.ui.theme = "neon"
    cfg.providers = []
    cfg.normalize(paths)
    assert cfg.permissions.policies["terminal"] == "ask"
    assert cfg.permissions.overrides == {"terminal_run": "allow"}
    assert cfg.ui.theme == "system"
    assert [p.name for p in cfg.providers] == ["ollama"]


def test_apply_patch_updates_fields_with_coercion(paths):
    cfg = Config()
    cfg.normalize(paths)
    cfg.apply_patch(
        {
            "model": {"name": "llama3.2:1b", "temperature": 0.5, "max_tool_steps": 2.0},
            "ui": {"theme": "dark"},
            "permissions": {"policies": {"terminal": "deny"}, "overrides": {"browser_open": "ask"}},
            "speech": {"enabled": True},
            "rag": {"roots": [str(paths.docs_dir)]},
        }
    )
    assert cfg.model.name == "llama3.2:1b"
    assert cfg.model.temperature == 0.5
    assert cfg.model.max_tool_steps == 2 and isinstance(cfg.model.max_tool_steps, int)
    assert cfg.ui.theme == "dark"
    assert cfg.permissions.policies["terminal"] == "deny"
    assert cfg.permissions.overrides["browser_open"] == "ask"
    assert cfg.speech.enabled is True


@pytest.mark.parametrize(
    "patch",
    [
        {"nope": 1},
        {"model": {"nope": 1}},
        {"model": "fast"},
        {"model": {"temperature": 9.0}},
        {"model": {"num_ctx": 10}},
        {"model": {"timeout_sec": 0}},
        {"model": {"name": 123}},
        {"permissions": {"policies": {"terminal": "maybe"}}},
        {"permissions": {"overrides": {"terminal_run": "sometimes"}}},
        {"permissions": {"policies": "allow"}},
        {"version": 2},
        {"assistant_name": "Other"},
        {"server": {"port": 70000}},
        {"mcp_servers": "not-a-list"},
    ],
)
def test_apply_patch_rejects_bad_input(paths, patch):
    cfg = Config()
    cfg.normalize(paths)
    with pytest.raises(ConfigError):
        cfg.apply_patch(patch)


def test_invalid_values_are_normalized_not_persisted(paths):
    cfg = Config()
    cfg.apply_patch({"ui": {"theme": "blue"}, "model": {"name": "llama3.2:1b"}})
    cfg.normalize(paths)
    assert cfg.ui.theme == "system"
    assert cfg.model.name == "llama3.2:1b"


def test_apply_patch_is_not_a_dict(paths):
    with pytest.raises(ConfigError):
        Config().apply_patch(["nope"])  # type: ignore[arg-type]


def test_apply_patch_list_and_mcp_entries(paths):
    cfg = Config()
    cfg.normalize(paths)
    cfg.apply_patch(
        {
            "mcp_servers": [
                {"name": "demo", "command": "python", "args": ["-m", "demo"], "env": {"DEMO": "1"}, "enabled": True}
            ],
            "plugins": {"enabled": ["notes"], "dirs": [str(paths.home / "extra-plugins")]},
        }
    )
    assert [s.name for s in cfg.mcp_servers] == ["demo"]
    assert cfg.mcp_servers[0].args == ["-m", "demo"]
    assert cfg.plugins.enabled == ["notes"]
    assert cfg.plugins.dirs == [str(paths.home / "extra-plugins")]


def test_save_and_load_roundtrip(paths):
    cfg = load_config(paths, apply_env=False)
    cfg.apply_patch(
        {
            "model": {"name": "qwen2.5:0.5b", "num_predict": 256},
            "ui": {"theme": "light"},
            "permissions": {"policies": {"terminal": "deny"}},
            "server": {"port": 9000},
        }
    )
    cfg.save(paths=paths)
    assert paths.config_file.exists()
    raw = json.loads(paths.config_file.read_text(encoding="utf-8"))
    assert "secret" not in paths.config_file.read_text(encoding="utf-8").lower()

    loaded = load_config(paths, apply_env=False)
    assert loaded.model.name == "qwen2.5:0.5b"
    assert loaded.model.num_predict == 256
    assert loaded.ui.theme == "light"
    assert loaded.permissions.policies["terminal"] == "deny"
    assert loaded.server.port == 9000
    assert raw["assistant_name"] == "IBI"


def test_load_tolerates_corrupt_values(paths):
    paths.ensure()
    paths.config_file.write_text(
        json.dumps({"model": {"num_ctx": "lots", "name": "llama3.2:1b"}, "ui": {"theme": "bogus"}, "unknown": 1}),
        encoding="utf-8",
    )
    cfg = load_config(paths, apply_env=False)
    assert cfg.model.name == "llama3.2:1b"
    assert cfg.model.num_ctx == 4096
    assert cfg.ui.theme == "system"


def test_load_rejects_non_json(paths):
    paths.ensure()
    paths.config_file.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(paths, apply_env=False)


def test_env_overrides(paths, monkeypatch):
    monkeypatch.setenv("IBI_MODEL", "llama3.2:3b")
    monkeypatch.setenv("IBI_PORT", "9100")
    monkeypatch.setenv("IBI_LOCAL_ONLY", "false")
    monkeypatch.setenv("IBI_THEME", "dark")
    monkeypatch.setenv("IBI_NUM_CTX", "2048")
    monkeypatch.setenv("IBI_OPEN_BROWSER", "0")
    monkeypatch.setenv("IBI_KEEP_ALIVE", "0")
    cfg = load_config(paths)
    assert cfg.model.name == "llama3.2:3b"
    assert cfg.server.port == 9100
    assert cfg.privacy.local_only is False
    assert cfg.ui.theme == "dark"
    assert cfg.model.num_ctx == 2048
    assert cfg.server.open_browser is False
    assert cfg.model.keep_alive == "0"
    # apply_env=False ignores the environment
    assert load_config(paths, apply_env=False).model.name == "qwen2.5:1.5b"


def test_overrides_are_applied_after_file(paths):
    load_config(paths, apply_env=False).save(paths=paths)
    cfg = load_config(paths, overrides={"model": {"name": "llama3.2:1b"}}, apply_env=False)
    assert cfg.model.name == "llama3.2:1b"


def test_sanitized_hides_token(paths, monkeypatch):
    cfg = Config()
    cfg.server.token = "super-secret-fixed-token"
    data = cfg.sanitized()
    assert "token" not in data["server"]
    assert data["server"]["has_token"] is True
    assert "super-secret-fixed-token" not in json.dumps(data)
    plain = Config().sanitized()
    assert plain["server"]["has_token"] is False
    monkeypatch.setenv("IBI_API_TOKEN", "from-env")
    assert Config().sanitized()["server"]["has_token"] is True
