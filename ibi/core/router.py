"""Deterministic fast-path router.

Common commands (time, volume, open app, reminders, document search …) are
mapped straight to a tool without calling an LLM. On a 5th-gen i7 this turns a
5–15 second model round-trip into a few milliseconds.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Route:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    rule: str = ""
    reply: str | None = None


_TIME_RE = re.compile(
    r"^(?:hey\s+ibi[,\s]+)?(?:what(?:'s| is) (?:the )?time|what time is it|current time|time now|"
    r"what(?:'s| is) (?:today's |the )?date|what day is (?:it|today)|today's date|tell me the (?:time|date))\??$",
    re.I,
)
_SYSINFO_RE = re.compile(
    r"\b(battery|battery status|cpu usage|ram usage|memory usage|system status|system info|disk space|free disk space|"
    r"how much (?:ram|memory)|how much disk)\b",
    re.I,
)
_REMINDERS_LIST_RE = re.compile(r"^(?:please\s+)?(?:show|list|view|what are)\s+(?:my\s+|the\s+)?reminders?$", re.I)
_REMIND_RE = re.compile(r"^(?:please\s+)?remind me(?:\s+to)?\s+(.+)$", re.I)
_REMIND_DUE_RE = re.compile(
    r"\s+(?:(?:at|by|on)\s+(?P<clock>[0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?|tomorrow.*|today.*|tonight|noon|midnight)"
    r"|(?P<relative>in\s+\d+\s+(?:minutes?|mins?|hours?|hrs?))"
    r"|(?P<day>tomorrow(?:\s+(?:at\s+)?[0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?)?|tonight|today))$",
    re.I,
)
_DOCS_SEARCH_RE = re.compile(
    r"^(?:search|look up|find|check)\s+(?:in\s+)?(?:my\s+|the\s+)?(?:documents|docs|notes|files)\s+(?:for\s+)?(.+)$",
    re.I,
)
_REMIND_LEAD_DUE_RE = re.compile(
    r"^(?P<due>in\s+\d+\s+(?:minutes?|mins?|hours?|hrs?)|tomorrow(?:\s+(?:at\s+)?[0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?)?|tonight|today|"
    r"at\s+[0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?)\s+(?:to\s+)?(?P<task>.+)$",
    re.I,
)
_SCREENSHOT_RE = re.compile(
    r"^(?:take (?:a )?screenshot|capture (?:a )?screenshot|screenshot|capture (?:the )?screen)"
    r"(?:\s+of\s+(?:my\s+|the\s+)?screen)?$",
    re.I,
)
_MEDIA_RE = re.compile(
    r"^(?:please\s+)?(play|pause|resume|unpause|next|previous|prev|skip|stop)\s+(?:the\s+)?(?:music|song|track|video|media|playback|audio)$",
    re.I,
)
_YOUTUBE_RE = re.compile(r"^(?:play|watch|search(?: for)?)\s+(.+?)\s+on\s+youtube$", re.I)
_YOUTUBE2_RE = re.compile(r"^youtube\s+(?:search\s+)?(?:for\s+)?(.+)$", re.I)
_WEB_SEARCH_RE = re.compile(r"^(?:search the web for|search online for|search for|google|look up)\s+(.+)$", re.I)
_OPEN_RE = re.compile(r"^(?:please\s+)?(?:open|launch|start)\s+(.+)$", re.I)
_TYPE_RE = re.compile(r"^type\s+(.+)$", re.I)
_URL_RE = re.compile(r"^(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$", re.I)
_WEATHER_CITY_RE = re.compile(r"\bweather\s+(?:like\s+)?in\s+([a-zA-Z ,'-]+)$", re.I)


class Router:
    """Rule-based router. ``available`` decides whether a matched tool is registered."""

    def __init__(self, available: Callable[[str], bool] | None = None):
        self._available = available or (lambda _name: True)

    def _make(self, tool: str, args: dict[str, Any], rule: str) -> Route | None:
        if not self._available(tool):
            return None
        return Route(tool=tool, args=args, rule=rule)

    def route(self, text: str) -> Route | None:
        raw = (text or "").strip()
        if not raw or len(raw) > 500:
            return None
        t = re.sub(r"\s+", " ", raw).strip().rstrip("!?.,;: ")
        words = t.split()

        if _TIME_RE.match(t):
            return self._make("time_now", {}, "time")

        if _SYSINFO_RE.search(t) and len(words) <= 9:
            return self._make("system_info", {}, "system_info")

        if _REMINDERS_LIST_RE.match(t):
            return self._make("reminders_list", {}, "reminders_list")
        m = _REMIND_RE.match(t)
        if m:
            body = m.group(1).strip()
            due = ""
            dm = _REMIND_DUE_RE.search(body)
            if dm:
                due = (dm.group("clock") or dm.group("relative") or dm.group("day") or "").strip()
                body = body[: dm.start()].strip()
            else:
                # "remind me in 10 minutes to take a break" puts the time first.
                lm = _REMIND_LEAD_DUE_RE.match(body)
                if lm:
                    due = lm.group("due").strip()
                    body = lm.group("task").strip()
            if body:
                args = {"text": body}
                if due:
                    args["due"] = due
                return self._make("reminders_add", args, "reminders_add")

        m = _DOCS_SEARCH_RE.match(t)
        if m:
            return self._make("docs_search", {"query": m.group(1).strip()}, "docs_search")

        if re.search(r"\bweather\b", t, re.I) and len(words) <= 8 and not re.search(r"\b(write|poem|why|app|api)\b", t, re.I):
            cm = _WEATHER_CITY_RE.search(t)
            city = cm.group(1).strip() if cm else ""
            return self._make("weather_get", {"city": city}, "weather")

        if _SCREENSHOT_RE.match(t):
            return self._make("desktop_screenshot", {}, "screenshot")

        if re.search(r"\b(volume|mute|unmute|louder|quieter)\b", t, re.I) and len(words) <= 8:
            if re.search(r"\b(up|increase|raise|louder|higher|max)\b", t, re.I):
                return self._make("desktop_volume", {"action": "up"}, "volume_up")
            if re.search(r"\b(down|decrease|lower|quieter|softer|min)\b", t, re.I):
                return self._make("desktop_volume", {"action": "down"}, "volume_down")
            if re.search(r"\b(mute|unmute)\b", t, re.I):
                return self._make("desktop_volume", {"action": "mute"}, "volume_mute")

        if re.search(r"\b(brightness|brighten|dimmer|dim the screen)\b", t, re.I) and len(words) <= 8:
            if re.search(r"\b(up|increase|raise|brighter|brighten|higher|more)\b", t, re.I):
                return self._make("desktop_brightness", {"action": "up"}, "brightness_up")
            if re.search(r"\b(down|decrease|lower|dim|dimmer|less|reduce)\b", t, re.I):
                return self._make("desktop_brightness", {"action": "down"}, "brightness_down")

        m = _MEDIA_RE.match(t)
        if m:
            verb = m.group(1).lower()
            if verb in ("next", "skip"):
                action = "next"
            elif verb in ("previous", "prev"):
                action = "prev"
            elif verb in ("pause", "stop"):
                action = "pause"
            else:
                action = "play"
            return self._make("desktop_media", {"action": action}, "media")

        m = _YOUTUBE_RE.match(t) or _YOUTUBE2_RE.match(t)
        if m:
            query = m.group(1).strip(" \"'")
            if query:
                url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
                return self._make("web_open", {"url": url}, "youtube")
        if re.match(r"^open youtube$", t, re.I):
            return self._make("web_open", {"url": "https://www.youtube.com"}, "open_youtube")

        if _DOCS_SEARCH_RE.match(t) is None:
            m = _WEB_SEARCH_RE.match(t)
            if m and not re.search(r"\b(documents|docs|notes|files|workspace|project)\b", t, re.I):
                query = m.group(1).strip()
                if query:
                    return self._make("web_search", {"query": query}, "web_search")

        m = _OPEN_RE.match(t)
        if m:
            target = m.group(1).strip(" \"'")
            if target:
                lower = target.lower()
                blocked = {"file", "folder", "the file", "the folder", "directory", "document", "project", "workspace"}
                if (
                    lower not in blocked
                    and " and " not in f" {lower} "
                    and len(target.split()) <= 4
                    and not re.search(r"\b(file|folder|directory|project|workspace|path)\b", lower)
                ):
                    if _URL_RE.match(target):
                        url = target if target.lower().startswith(("http://", "https://")) else "https://" + target
                        return self._make("web_open", {"url": url}, "open_url")
                    return self._make("desktop_open_app", {"name": target}, "open_app")

        m = _TYPE_RE.match(t)
        if m:
            body = m.group(1).strip()
            if body:
                return self._make("desktop_type_text", {"text": body}, "type_text")

        return None


DEFAULT_ROUTER = Router()
