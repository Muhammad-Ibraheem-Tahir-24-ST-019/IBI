"""System tools: clock, hardware summary, screenshots."""

from __future__ import annotations

import datetime as _dt
from typing import Any

from .. import osops, sysinfo
from ..core.tools import ToolContext, ToolRegistry, ToolSpec


def _time_now(args: dict[str, Any], ctx: ToolContext) -> str:
    now = _dt.datetime.now().astimezone()
    clock = now.strftime("%I:%M %p").lstrip("0")
    return f"It's {clock} on {now.strftime('%A, %d %B %Y')}."


def _system_info(args: dict[str, Any], ctx: ToolContext) -> str:
    return sysinfo.format_system_summary(sysinfo.system_summary())


def _screenshot(args: dict[str, Any], ctx: ToolContext) -> str:
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = ctx.services.paths.screenshots_dir / f"screen_{stamp}.png"
    saved = osops.screenshot(path)
    return f"Screenshot saved to {saved}"


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="time_now",
            description="Get the current local date and time.",
            parameters={"type": "object", "properties": {}},
            handler=_time_now,
            category="system",
            risk="safe",
            keywords=("time", "date", "clock", "day", "today", "now"),
        )
    )
    registry.register(
        ToolSpec(
            name="system_info",
            description="Report CPU, RAM, disk and battery status of this computer.",
            parameters={"type": "object", "properties": {}},
            handler=_system_info,
            category="system",
            risk="safe",
            keywords=("cpu", "ram", "memory", "battery", "disk", "system", "status", "performance"),
        )
    )
    registry.register(
        ToolSpec(
            name="desktop_screenshot",
            description="Take a screenshot of the current screen and save it as a PNG file.",
            parameters={"type": "object", "properties": {}},
            handler=_screenshot,
            category="desktop",
            risk="confirm",
            keywords=("screenshot", "screen", "capture", "snapshot", "desktop"),
        )
    )
