"""Plugin discovery and loading. Plugins are only imported when explicitly enabled."""

from __future__ import annotations

import importlib.util
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

from .api import PluginContext

PLUGIN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,39}$")


class PluginError(RuntimeError):
    """A plugin could not be found, loaded or initialised."""


class PluginManager:
    def __init__(self, services: Any, logger: logging.Logger | None = None):
        self.services = services
        self.log = logger or logging.getLogger("ibi.plugins")
        self.loaded: dict[str, PluginContext] = {}
        self.modules: dict[str, Any] = {}
        self.errors: dict[str, str] = {}

    # ------------------------------------------------------------- discovery
    def search_dirs(self) -> list[Path]:
        dirs: list[Path] = []
        candidates = [self.services.paths.plugins_dir, *self.services.config.plugins.dirs]
        for raw in candidates:
            if not str(raw).strip():
                continue
            path = Path(raw).expanduser()
            if path.is_dir() and path not in dirs:
                dirs.append(path)
        return dirs

    def discover(self) -> list[dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        enabled = set(self.services.config.plugins.enabled)
        for base in self.search_dirs():
            try:
                children = sorted(p for p in base.iterdir() if p.is_dir())
            except OSError:
                continue
            for child in children:
                manifest_path = child / "plugin.json"
                if not manifest_path.is_file():
                    continue
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    self.errors[child.name] = f"Invalid plugin.json: {exc}"
                    continue
                if not isinstance(manifest, dict):
                    self.errors[child.name] = "plugin.json must contain a JSON object"
                    continue
                name = str(manifest.get("name") or child.name).strip()
                if not PLUGIN_NAME_RE.match(name):
                    self.errors[name or child.name] = "Invalid plugin name (use 2-40 lowercase letters, digits, '_' or '-')"
                    continue
                if name in found:
                    continue
                entry = str(manifest.get("entry") or "plugin.py")
                ctx = self.loaded.get(name)
                found[name] = {
                    "name": name,
                    "version": str(manifest.get("version") or "0.1.0")[:20],
                    "description": str(manifest.get("description") or "")[:300],
                    "author": str(manifest.get("author") or "")[:120],
                    "path": str(child),
                    "entry": entry,
                    "enabled": name in enabled,
                    "loaded": ctx is not None,
                    "tools": list(ctx.tools) if ctx is not None else [],
                    "error": self.errors.get(name, ""),
                }
        return sorted(found.values(), key=lambda item: item["name"])

    def _find(self, name: str) -> dict[str, Any] | None:
        for info in self.discover():
            if info["name"] == name:
                return info
        return None

    # -------------------------------------------------------------- lifecycle
    def load(self, name: str) -> PluginContext:
        if name in self.loaded:
            return self.loaded[name]
        if not PLUGIN_NAME_RE.match(name or ""):
            raise PluginError(f"Invalid plugin name: {name!r}")
        info = self._find(name)
        if info is None:
            folders = ", ".join(str(d) for d in self.search_dirs()) or "(no plugin folders exist yet)"
            raise PluginError(f"Plugin '{name}' was not found. Looked in: {folders}")
        plugin_dir = Path(info["path"]).resolve()
        entry_path = (plugin_dir / info["entry"]).resolve()
        if plugin_dir not in entry_path.parents:
            raise PluginError(f"Plugin '{name}': entry file must live inside the plugin folder.")
        if not entry_path.is_file():
            raise PluginError(f"Plugin '{name}': entry file is missing ({info['entry']}).")

        ctx = PluginContext(
            plugin_name=name,
            plugin_dir=plugin_dir,
            services=self.services,
            logger=logging.getLogger(f"ibi.plugins.{name}"),
        )
        module_name = f"ibi_plugin_{name.replace('-', '_')}"
        spec = importlib.util.spec_from_file_location(module_name, entry_path)
        if spec is None or spec.loader is None:
            raise PluginError(f"Plugin '{name}': cannot load {entry_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
            setup = getattr(module, "setup", None) or getattr(module, "register", None)
            if not callable(setup):
                raise PluginError(f"Plugin '{name}' must define setup(ctx).")
            setup(ctx)
        except Exception as exc:
            self.services.registry.unregister_source(f"plugin:{name}")
            sys.modules.pop(module_name, None)
            if isinstance(exc, PluginError):
                raise
            raise PluginError(f"Plugin '{name}' failed to load: {exc}") from exc
        self.loaded[name] = ctx
        self.modules[name] = module
        self.errors.pop(name, None)
        self.log.info("Plugin '%s' loaded (%d tool(s)).", name, len(ctx.tools))
        self._publish()
        return ctx

    def unload(self, name: str) -> bool:
        ctx = self.loaded.pop(name, None)
        self.services.registry.unregister_source(f"plugin:{name}")
        self.modules.pop(name, None)
        sys.modules.pop(f"ibi_plugin_{name.replace('-', '_')}", None)
        if ctx is None:
            return False
        self._publish()
        return True

    def load_enabled(self) -> list[str]:
        loaded: list[str] = []
        for name in list(self.services.config.plugins.enabled):
            try:
                self.load(name)
                loaded.append(name)
            except PluginError as exc:
                self.errors[name] = str(exc)
                self.log.warning("Plugin '%s' could not be loaded: %s", name, exc)
        self._publish()
        return loaded

    def reload(self) -> None:
        for name in list(self.loaded):
            self.unload(name)
        self.errors.clear()
        self.load_enabled()

    def _publish(self) -> None:
        try:
            self.services.bus.publish("plugins.updated", {"plugins": self.discover()})
        except Exception:
            pass

    def status(self) -> list[dict[str, Any]]:
        return self.discover()
