"""Filesystem locations used by IBI.

Everything IBI writes at runtime lives under a single home directory:

- Windows: ``%APPDATA%\\IBI`` (override with ``IBI_HOME``)
- Linux/macOS: ``$XDG_CONFIG_HOME/ibi`` or ``~/.config/ibi`` (override with ``IBI_HOME``)
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


def resolve_home(override: str | os.PathLike[str] | None = None) -> Path:
    if override:
        return Path(override).expanduser().resolve()
    env = os.environ.get("IBI_HOME", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "IBI"
        return Path.home() / "AppData" / "Roaming" / "IBI"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "ibi"
    return Path.home() / ".config" / "ibi"


@dataclass(frozen=True)
class Paths:
    home: Path
    config_file: Path
    env_file: Path
    db_file: Path
    logs_dir: Path
    workspace: Path
    plugins_dir: Path
    docs_dir: Path
    screenshots_dir: Path
    tmp_dir: Path
    cache_dir: Path

    def ensure(self) -> Paths:
        for d in (
            self.home,
            self.logs_dir,
            self.workspace,
            self.plugins_dir,
            self.docs_dir,
            self.screenshots_dir,
            self.tmp_dir,
            self.cache_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        return self

    def to_dict(self) -> dict[str, str]:
        return {
            "home": str(self.home),
            "config_file": str(self.config_file),
            "env_file": str(self.env_file),
            "db_file": str(self.db_file),
            "logs_dir": str(self.logs_dir),
            "workspace": str(self.workspace),
            "plugins_dir": str(self.plugins_dir),
            "docs_dir": str(self.docs_dir),
            "screenshots_dir": str(self.screenshots_dir),
            "tmp_dir": str(self.tmp_dir),
            "cache_dir": str(self.cache_dir),
        }


def get_paths(home: str | os.PathLike[str] | None = None) -> Paths:
    root = resolve_home(home)
    return Paths(
        home=root,
        config_file=root / "config.json",
        env_file=root / ".env",
        db_file=root / "ibi.db",
        logs_dir=root / "logs",
        workspace=root / "workspace",
        plugins_dir=root / "plugins",
        docs_dir=root / "documents",
        screenshots_dir=root / "screenshots",
        tmp_dir=root / "tmp",
        cache_dir=root / "cache",
    )
