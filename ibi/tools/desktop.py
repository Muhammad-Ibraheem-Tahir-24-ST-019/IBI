"""Desktop control tools. All are ``confirm`` actions (policy ``desktop``, default: ask)."""

from __future__ import annotations

from typing import Any

from .. import osops
from ..core.tools import ToolContext, ToolRegistry, ToolSpec


def _open_app(args: dict[str, Any], ctx: ToolContext) -> str:
    _, message = osops.open_app(args["name"])
    return message


def _web_open(args: dict[str, Any], ctx: ToolContext) -> str:
    _, message = osops.open_url(args["url"])
    return message


def _volume(args: dict[str, Any], ctx: ToolContext) -> str:
    _, message = osops.set_volume(args["action"])
    return message


def _brightness(args: dict[str, Any], ctx: ToolContext) -> str:
    _, message = osops.set_brightness(args["action"])
    return message


def _media(args: dict[str, Any], ctx: ToolContext) -> str:
    _, message = osops.media_control(args["action"])
    return message


def _type_text(args: dict[str, Any], ctx: ToolContext) -> str:
    _, message = osops.type_text(args["text"])
    return message


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="desktop_open_app",
            description="Open an installed application, system settings page or website by name (e.g. notepad, calculator, vs code, youtube).",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string", "maxLength": 120}},
                "required": ["name"],
            },
            handler=_open_app,
            category="desktop",
            risk="confirm",
            keywords=("open", "launch", "start", "run", "app", "application", "program", "notepad", "calculator", "browser"),
        )
    )
    registry.register(
        ToolSpec(
            name="web_open",
            description="Open an http(s) URL in the user's default web browser.",
            parameters={
                "type": "object",
                "properties": {"url": {"type": "string", "maxLength": 2048}},
                "required": ["url"],
            },
            handler=_web_open,
            category="desktop",
            risk="confirm",
            keywords=("open", "website", "url", "link", "youtube", "browser", "site"),
        )
    )
    registry.register(
        ToolSpec(
            name="desktop_volume",
            description="Change the system volume: action is up, down or mute (toggle).",
            parameters={
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["up", "down", "mute"]}},
                "required": ["action"],
            },
            handler=_volume,
            category="desktop",
            risk="confirm",
            keywords=("volume", "mute", "unmute", "louder", "quieter", "sound", "audio"),
        )
    )
    registry.register(
        ToolSpec(
            name="desktop_brightness",
            description="Change the screen brightness up or down (in 20% steps).",
            parameters={
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["up", "down"]}},
                "required": ["action"],
            },
            handler=_brightness,
            category="desktop",
            risk="confirm",
            keywords=("brightness", "bright", "dim", "screen", "display"),
        )
    )
    registry.register(
        ToolSpec(
            name="desktop_media",
            description="Control media playback: play/pause, next, previous or stop.",
            parameters={
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["play", "pause", "next", "prev", "stop"]}},
                "required": ["action"],
            },
            handler=_media,
            category="desktop",
            risk="confirm",
            keywords=("media", "music", "song", "pause", "resume", "next", "previous", "skip", "track", "playback"),
        )
    )
    registry.register(
        ToolSpec(
            name="desktop_type_text",
            description="Type text into the currently focused window using synthetic keyboard input.",
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string", "maxLength": 5000}},
                "required": ["text"],
            },
            handler=_type_text,
            category="desktop",
            risk="confirm",
            keywords=("type", "typing", "write", "keyboard", "text", "dictate"),
        )
    )
