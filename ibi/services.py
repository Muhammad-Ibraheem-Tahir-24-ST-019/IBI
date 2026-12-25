"""Services container: wires configuration, storage, providers, tools and background workers."""

from __future__ import annotations

import logging
from typing import Any

from .browser import BrowserSession
from .config import Config, load_config
from .core.agent import Agent
from .core.tasks import TaskQueue
from .core.tools import ToolRegistry
from .db import Database
from .events import EventBus
from .mcp.manager import MCPManager
from .paths import Paths, get_paths
from .plugins.loader import PluginManager
from .providers.registry import ProviderRegistry
from .rag.index import RagIndex
from .reminders import ReminderScheduler
from .secrets import SecretStore
from .security.permissions import PermissionManager
from .speech.stt import WhisperSTT
from .tools import register_builtin_tools


class Services:
    """Owns every long-lived object of one IBI instance (CLI, server, tests)."""

    def __init__(self, paths: Paths | None = None, config: Config | None = None, *, start_background: bool = False):
        self.paths = paths or get_paths()
        self.paths.ensure()
        self.secrets = SecretStore(self.paths.env_file)
        self.config = config or load_config(self.paths)
        self.log = logging.getLogger("ibi")
        self.db = Database(str(self.paths.db_file))
        self.bus = EventBus()
        self.permissions = PermissionManager(self.config)
        self.providers = ProviderRegistry(self.config, self.secrets)
        self.rag = RagIndex(self.db, self.config, self.providers, logging.getLogger("ibi.rag"))
        self.registry = ToolRegistry()
        # The browser session is created lazily (Playwright is only imported on first use),
        # so the tools can stay registered and the enabled flag is checked per call.
        self.browser = BrowserSession(self.config, self.paths.screenshots_dir, logging.getLogger("ibi.browser"))
        from .tools.browser_tools import register as register_browser_tools

        register_browser_tools(self.registry)
        register_builtin_tools(self.registry, self.config)
        self.tasks = TaskQueue(self.db, self.registry, self.config, self.permissions, self.bus, self)
        self.agent = Agent(
            self.config,
            self.db,
            self.registry,
            self.providers,
            self.permissions,
            self.bus,
            services=self,
            logger=logging.getLogger("ibi.agent"),
        )
        self.scheduler = ReminderScheduler(self.db, self.bus, logger=logging.getLogger("ibi.reminders"))
        self.mcp = MCPManager(self, logger=logging.getLogger("ibi.mcp"))
        self.plugins = PluginManager(self, logger=logging.getLogger("ibi.plugins"))
        self.stt = WhisperSTT(self.config, logger=logging.getLogger("ibi.stt"))
        self._started = False

    # -------------------------------------------------------------- lifecycle
    @property
    def started(self) -> bool:
        return self._started

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self.tasks.start()
        self.scheduler.start()
        try:
            self.mcp.start()
        except Exception as exc:  # MCP failures must never stop the app
            self.log.warning("Could not start MCP servers: %s", exc)
        try:
            self.plugins.load_enabled()
        except Exception as exc:
            self.log.warning("Could not load plugins: %s", exc)

    def stop(self) -> None:
        self._started = False
        for name, action in (
            ("scheduler", self.scheduler.stop),
            ("tasks", self.tasks.stop),
            ("mcp", self.mcp.stop),
            ("browser", self.browser.close if self.browser is not None else None),
            ("database", self.db.close),
        ):
            if action is None:
                continue
            try:
                action()
            except Exception as exc:
                self.log.debug("Error stopping %s: %s", name, exc)

    # --------------------------------------------------------------- settings
    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Validate, persist and apply a partial settings update. Raises ConfigError on bad input."""
        self.config.apply_patch(patch)
        self.config.normalize(self.paths)
        self.config.save(paths=self.paths)
        self.providers.rebuild()
        self.providers.invalidate()
        sanitized = self.config.sanitized()
        self.bus.publish("settings.updated", {"settings": sanitized})
        return sanitized

    def set_secret(self, name: str, value: str) -> None:
        self.secrets.set(name, value)
        self.providers.rebuild()
        self.bus.publish("secrets.updated", {"names": self.secret_names()})

    def delete_secret(self, name: str) -> bool:
        removed = self.secrets.delete(name)
        self.providers.rebuild()
        self.bus.publish("secrets.updated", {"names": self.secret_names()})
        return removed

    def secret_names(self) -> list[str]:
        """Names of secrets relevant to IBI (configured provider keys plus anything stored locally)."""
        names = {p.api_key_env for p in self.config.providers if p.api_key_env}
        names.update(self.secrets.stored_names())
        return sorted(n for n in names if n)
