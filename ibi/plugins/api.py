"""Plugin API: the small context object handed to each plugin's ``setup(ctx)``."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.tools import TOOL_NAME_RE, ToolSpec


@dataclass
class PluginContext:
    plugin_name: str
    plugin_dir: Path
    services: Any
    logger: logging.Logger
    tools: list[str] = field(default_factory=list)

    # ----------------------------------------------------------- convenience
    @property
    def registry(self) -> Any:
        return self.services.registry

    @property
    def config(self) -> Any:
        return self.services.config

    @property
    def db(self) -> Any:
        return self.services.db

    @property
    def paths(self) -> Any:
        return self.services.paths

    # --------------------------------------------------------------- register
    def register_tool(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any],
        handler: Callable[[dict[str, Any], Any], Any],
        *,
        risk: str = "confirm",
        keywords: tuple[str, ...] | list[str] = (),
        validator: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> str:
        """Register a tool exposed to the assistant.

        Plugin tools always use the ``plugins`` permission category, so the user
        controls them with ``permissions.policies.plugins`` (default: ask) or a
        per-tool override. ``handler(args, ctx)`` receives the validated argument
        dict and an ``ibi.core.tools.ToolContext`` and may return a string, a
        ``ToolResult`` or ``(ok, message)``.
        """
        if not isinstance(name, str) or not TOOL_NAME_RE.match(name):
            raise ValueError(f"Plugin '{self.plugin_name}': invalid tool name {name!r}")
        if risk not in ("safe", "confirm"):
            raise ValueError(f"Plugin '{self.plugin_name}': risk must be 'safe' or 'confirm'")
        spec = ToolSpec(
            name=name,
            description=str(description)[:500],
            parameters=parameters,
            handler=handler,
            category="plugins",
            risk=risk,
            source=f"plugin:{self.plugin_name}",
            keywords=tuple(keywords),
            validator=validator,
        )
        self.registry.register(spec)
        self.tools.append(name)
        return name
