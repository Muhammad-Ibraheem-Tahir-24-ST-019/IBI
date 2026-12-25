"""Built-in tool modules."""

from __future__ import annotations

from typing import Any

from ..core.tools import ToolRegistry


def register_builtin_tools(registry: ToolRegistry, config: Any = None) -> list[str]:
    """Register the built-in tools, skipping modules disabled in configuration."""
    from . import desktop, docs, files, reminders, system_tools, terminal, web

    modules = [system_tools, web, files, terminal, desktop, reminders, docs]
    if config is not None:
        if not config.web.enabled:
            modules.remove(web)
        if not config.terminal.enabled:
            modules.remove(terminal)
        if not config.rag.enabled:
            modules.remove(docs)
    for module in modules:
        module.register(registry)
    return registry.names()


__all__ = ["register_builtin_tools"]
