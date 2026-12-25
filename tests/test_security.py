"""Permissions, secret storage and log redaction."""

from __future__ import annotations

import logging
import os
import stat
import sys

import pytest

from ibi.config import Config
from ibi.logging_setup import Redactor, configure_redaction, redact, setup_logging
from ibi.secrets import SecretError, SecretStore, scrub_env
from ibi.security.permissions import PermissionManager


# --------------------------------------------------------------------------
# PermissionManager
# --------------------------------------------------------------------------
def test_policy_defaults_and_overrides():
    cfg = Config()
    cfg.permissions.overrides = {"terminal_run": "allow", "browser_open": "deny"}
    pm = PermissionManager(cfg)
    assert pm.policy_for("terminal_run", "terminal", "confirm") == "allow"
    assert pm.policy_for("browser_open", "browser", "confirm") == "deny"
    assert pm.policy_for("terminal_other", "terminal", "confirm") == "ask"
    assert pm.policy_for("files_read", "files_read", "safe") == "allow"
    # Unknown category falls back on the tool's risk level.
    assert pm.policy_for("mystery", "unknown-category", "confirm") == "ask"
    assert pm.policy_for("mystery", "unknown-category", "safe") == "allow"


def test_decide_matrix():
    cfg = Config()
    pm = PermissionManager(cfg)
    assert pm.decide("time_now", "system", "safe").decision == "allow"
    ask = pm.decide("terminal_run", "terminal", "confirm")
    assert ask.decision == "ask" and not ask.allowed
    assert pm.decide("terminal_run", "terminal", "confirm", approved=True).decision == "allow"

    cfg.permissions.policies["desktop"] = "deny"
    denied = pm.decide("desktop_screenshot", "desktop", "confirm", approved=True)
    assert denied.decision == "deny" and "disabled" in denied.reason

    # Hard-deny validators win over every policy, including approved runs.
    cfg.permissions.overrides = {"terminal_run": "allow"}
    hard = pm.decide("terminal_run", "terminal", "confirm", approved=True, hard_deny_reason="Blocked for safety: test.")
    assert hard.decision == "deny" and hard.policy == "blocked"
    assert "Blocked for safety" in hard.reason


def test_summary_is_a_copy():
    cfg = Config()
    pm = PermissionManager(cfg)
    summary = pm.summary()
    summary["policies"]["terminal"] = "allow"
    assert cfg.permissions.policies["terminal"] == "ask"


# --------------------------------------------------------------------------
# SecretStore
# --------------------------------------------------------------------------
def test_secrets_roundtrip_and_file_permissions(tmp_path, monkeypatch):
    monkeypatch.delenv("IBI_TEST_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    store = SecretStore(env_file)
    store.set("IBI_TEST_API_KEY", "sk-test-1234567890")
    try:
        assert store.get("IBI_TEST_API_KEY") == "sk-test-1234567890"
        assert store.has("IBI_TEST_API_KEY")
        assert store.stored_names() == ["IBI_TEST_API_KEY"]
        assert env_file.exists()
        if sys.platform != "win32":
            assert stat.S_IMODE(os.stat(env_file).st_mode) == 0o600
        # A fresh store reads the same value back from disk.
        again = SecretStore(env_file)
        assert again.stored_names() == ["IBI_TEST_API_KEY"]
        assert again.get("IBI_TEST_API_KEY") == "sk-test-1234567890"
        # Values with spaces are quoted and parsed back intact.
        again.set("IBI_TEST_TOKEN", "value with spaces")
        assert SecretStore(env_file).get("IBI_TEST_TOKEN") == "value with spaces"
        # Deleting removes it from the file and from the in-memory map.
        assert again.delete("IBI_TEST_TOKEN") is True
        assert "IBI_TEST_TOKEN" not in SecretStore(env_file).stored_names()
        assert "IBI_TEST_TOKEN" not in os.environ  # deletion also revokes the in-process copy
        assert again.delete("IBI_TEST_TOKEN") is False
        # Values inherited from the real process environment are never removed by delete().
        monkeypatch.setenv("FROM_ENV_ONLY", "env-value")
        assert again.delete("FROM_ENV_ONLY") is False
        assert os.environ.get("FROM_ENV_ONLY") == "env-value"
    finally:
        monkeypatch.delenv("IBI_TEST_API_KEY", raising=False)
        monkeypatch.delenv("IBI_TEST_TOKEN", raising=False)


def test_secret_validation_and_env_precedence(tmp_path, monkeypatch):
    store = SecretStore(tmp_path / ".env")
    for bad_name in ("", "lowercase", "1ABC", "BAD-NAME", "A", "X" * 80):
        with pytest.raises(SecretError):
            store.set(bad_name, "value")
    for bad_value in ("", "   ", "line1\nline2", "x" * 9000, 123):
        with pytest.raises(SecretError):
            store.set("VALID_NAME", bad_value)  # type: ignore[arg-type]
    assert store.delete("bad name") is False

    # Values inherited from the process environment are visible even when not stored in .env.
    monkeypatch.setenv("FROM_ENV_ONLY", "env-value")
    assert store.get("FROM_ENV_ONLY") == "env-value"
    assert "FROM_ENV_ONLY" in store.names()
    assert "FROM_ENV_ONLY" not in store.stored_names()
    # Setting through the store updates both the file and the current process environment.
    store.set("FROM_ENV_ONLY", "file-value")
    assert store.get("FROM_ENV_ONLY") == "file-value"
    assert "FROM_ENV_ONLY" in store.stored_names()


def test_securely_quoted_values_survive_reload(tmp_path, monkeypatch):
    monkeypatch.delenv("QUOTED_KEY", raising=False)
    env_file = tmp_path / ".env"
    store = SecretStore(env_file)
    value = 'p@ss "word" #1'
    store.set("QUOTED_KEY", value)
    assert SecretStore(env_file).get("QUOTED_KEY") == value
    monkeypatch.delenv("QUOTED_KEY", raising=False)


def test_scrub_env_removes_sensitive_names():
    env = {
        "PATH": "/usr/bin",
        "OPENAI_API_KEY": "sk-abc",
        "MY_TOKEN": "tok",
        "DB_PASSWORD": "pw",
        "SOME_SECRET": "s",
        "GITHUB_AUTH": "x",
        "HOME": "/home/user",
    }
    cleaned = scrub_env(env)
    assert cleaned == {"PATH": "/usr/bin", "HOME": "/home/user"}


# --------------------------------------------------------------------------
# Redaction & logging
# --------------------------------------------------------------------------
def test_redactor_patterns():
    r = Redactor(["my-custom-secret-value"])
    assert "secret-token-123456" not in r.redact("Authorization: Bearer secret-token-123456").replace("Bearer ", "")
    assert r.redact("key is sk-abcdefghijklmnopqr") == "key is [redacted]"
    assert r.redact("token ghp_abcdefghijklmnopqrstuvwxyz012345") == "token [redacted]"
    assert "ghp_" not in r.redact("x ghp_abcdefghijklmnopqrstuvwxyz012345 y")
    assert "github_pat_" not in r.redact("x github_pat_abcdefghijklmnopqrstuv y")
    assert "AIza" not in r.redact("x AIzaSyA1234567890abcdefghijklmnopqrstu y")
    assert "hunter2secret" not in r.redact("password=hunter2secret")
    assert "abc123" not in r.redact('api_key: "abc123"')
    assert "my-custom-secret-value" not in r.redact("value my-custom-secret-value here")
    assert r.redact("nothing sensitive here") == "nothing sensitive here"
    assert r.redact("") == ""


def test_configure_redaction_extends_global(monkeypatch):
    token = "ibi-test-custom-token-9f8e7d"
    configure_redaction([token])
    assert token not in redact(f"using {token} to call")
    # Extending redaction never forgets values that were already registered.
    configure_redaction([])
    assert token not in redact(f"using {token} to call")


def test_setup_logging_writes_redacted_file(tmp_path):
    secrets_dir = tmp_path / "logs"
    logger = setup_logging(secrets_dir, level="INFO", console=False)
    try:
        logger.info("Token value is sk-supersecret0123456789 and bearer abcdefgh12345678")
        for handler in logger.handlers:
            handler.flush()
        text = (secrets_dir / "ibi.log").read_text(encoding="utf-8")
        assert "sk-supersecret0123456789" not in text
        assert "abcdefgh12345678" not in text
        assert "[redacted]" in text
        # Calling setup twice must not duplicate handlers.
        count = len(logger.handlers)
        setup_logging(secrets_dir, level="INFO", console=False)
        assert len(logger.handlers) == count
    finally:
        for handler in list(logger.handlers):
            if getattr(handler, "baseFilename", "").startswith(str(tmp_path)):
                logger.removeHandler(handler)
                handler.close()
            elif getattr(handler, "_ibi_console", False):
                logger.removeHandler(handler)
        logger.setLevel(logging.WARNING)
