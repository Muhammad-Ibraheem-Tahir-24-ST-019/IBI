"""Browser automation tools (Playwright). All use category ``browser`` (default policy: ask)."""

from __future__ import annotations

from typing import Any

from ..browser import BrowserError, BrowserSession
from ..core.tools import ToolContext, ToolRegistry, ToolSpec


def _session(ctx: ToolContext) -> BrowserSession:
    if not ctx.config.browser.enabled:
        raise BrowserError("Browser automation is disabled in settings (browser.enabled=false).")
    browser = getattr(ctx.services, "browser", None) if ctx.services is not None else None
    if browser is None:
        raise BrowserError("Browser automation is not available in this session.")
    return browser


def _open(args: dict[str, Any], ctx: ToolContext) -> str:
    info = _session(ctx).open(args["url"])
    return f"Opened {info['url']}\nTitle: {info['title'] or '(untitled)'}"


def _read(args: dict[str, Any], ctx: ToolContext) -> str:
    info = _session(ctx).read(args.get("url") or None, max_chars=int(args.get("max_chars") or ctx.config.web.max_chars))
    tail = "\n…[truncated]" if info["truncated"] else ""
    return f"URL: {info['url']}\nTitle: {info['title'] or '(untitled)'}\n\n{info['text']}{tail}"


def _click(args: dict[str, Any], ctx: ToolContext) -> str:
    info = _session(ctx).click(args["selector"])
    return f"Clicked {info['clicked']}. Now at {info['url']} — {info['title'] or '(untitled)'}"


def _type(args: dict[str, Any], ctx: ToolContext) -> str:
    info = _session(ctx).type_text(args["selector"], args["text"], submit=bool(args.get("submit")))
    action = "Typed and pressed Enter" if info["submitted"] else "Typed"
    return f"{action} in {info['typed_into']}. Page: {info['url']} — {info['title'] or '(untitled)'}"


def _press(args: dict[str, Any], ctx: ToolContext) -> str:
    info = _session(ctx).press(args["key"])
    return f"Pressed {info['pressed']}. Page: {info['url']} — {info['title'] or '(untitled)'}"


def _scroll(args: dict[str, Any], ctx: ToolContext) -> str:
    info = _session(ctx).scroll(args.get("direction") or "down", int(args.get("amount") or 700))
    return f"Scrolled {info['scrolled']} on {info['url']}."


def _links(args: dict[str, Any], ctx: ToolContext) -> str:
    info = _session(ctx).links(int(args.get("limit") or 30))
    links = info["links"]
    if not links:
        return f"No links found on {info['url']}."
    lines = [f"{i}. {item['text'] or '(no text)'} — {item['href']}" for i, item in enumerate(links, 1)]
    return f"Links on {info['url']} ({info['title'] or 'untitled'}):\n" + "\n".join(lines)


def _screenshot(args: dict[str, Any], ctx: ToolContext) -> str:
    info = _session(ctx).screenshot()
    return f"Screenshot of {info['url']} saved to {info['path']}"


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="browser_open",
            description="Open a URL in the headless automation browser (navigate to a page).",
            parameters={
                "type": "object",
                "properties": {"url": {"type": "string", "maxLength": 2048}},
                "required": ["url"],
            },
            handler=_open,
            category="browser",
            risk="confirm",
            keywords=("browser", "navigate", "open", "website", "page", "chrome", "headless"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_read",
            description="Read the visible text of a web page in the automation browser (opens the URL first when given).",
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "maxLength": 2048},
                    "max_chars": {"type": "integer", "minimum": 200, "maximum": 6000},
                },
            },
            handler=_read,
            category="browser",
            risk="confirm",
            keywords=("browser", "read", "page", "website", "text", "article", "content", "scrape"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_click",
            description="Click an element on the current page using a CSS selector.",
            parameters={
                "type": "object",
                "properties": {"selector": {"type": "string", "maxLength": 400}},
                "required": ["selector"],
            },
            handler=_click,
            category="browser",
            risk="confirm",
            keywords=("browser", "click", "button", "link", "select", "submit"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_type",
            description="Fill a text field on the current page (CSS selector) and optionally press Enter to submit.",
            parameters={
                "type": "object",
                "properties": {
                    "selector": {"type": "string", "maxLength": 400},
                    "text": {"type": "string", "maxLength": 2000},
                    "submit": {"type": "boolean"},
                },
                "required": ["selector", "text"],
            },
            handler=_type,
            category="browser",
            risk="confirm",
            keywords=("browser", "type", "fill", "input", "form", "search", "textbox", "submit"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_press",
            description="Press a keyboard key in the automation browser (Enter, Escape, Tab, PageDown, ...).",
            parameters={
                "type": "object",
                "properties": {"key": {"type": "string", "maxLength": 40}},
                "required": ["key"],
            },
            handler=_press,
            category="browser",
            risk="confirm",
            keywords=("browser", "key", "press", "enter", "escape", "tab", "keyboard"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_scroll",
            description="Scroll the current page up or down.",
            parameters={
                "type": "object",
                "properties": {
                    "direction": {"type": "string", "enum": ["down", "up", "top", "bottom"]},
                    "amount": {"type": "integer", "minimum": 100, "maximum": 5000},
                },
            },
            handler=_scroll,
            category="browser",
            risk="confirm",
            keywords=("browser", "scroll", "page", "down", "up", "more"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_links",
            description="List the links on the current page with their text and URLs.",
            parameters={
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}},
            },
            handler=_links,
            category="browser",
            risk="confirm",
            keywords=("browser", "links", "urls", "list", "page", "navigate"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_screenshot",
            description="Save a PNG screenshot of the current browser page.",
            parameters={"type": "object", "properties": {}},
            handler=_screenshot,
            category="browser",
            risk="confirm",
            keywords=("browser", "screenshot", "capture", "page", "image"),
        )
    )
