"""Playwright-backed browser automation (optional extra: ``pip install ibi-assistant[browser]``).

Playwright's sync API is bound to the thread that created it, so every browser
operation is executed on one dedicated worker thread. Chromium is launched
lazily on first use and stays warm until ``close()``.
"""

from __future__ import annotations

import concurrent.futures
import concurrent.futures as _futures
import datetime as _dt
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import Config

VIEWPORT_MAX_CHARS = 6000


class BrowserError(RuntimeError):
    """A browser action failed or Playwright is not installed."""


_NAVIGATION_ERRORS = (
    "net::ERR_NAME_NOT_RESOLVED",
    "net::ERR_CONNECTION_REFUSED",
    "net::ERR_INTERNET_DISCONNECTED",
    "net::ERR_CONNECTION_TIMED_OUT",
    "net::ERR_ADDRESS_UNREACHABLE",
    "net::ERR_CERT",
    "net::ERR_ABORTED",
)


def _friendly_error(exc: Exception) -> str:
    message = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
    if "Executable doesn't exist" in message or "playwright install" in message:
        return "Chromium is not installed for Playwright. Run: python -m playwright install chromium"
    if "Timeout" in message or "timeout" in message.lower():
        return f"The browser action timed out ({message[:160]})."
    for marker in _NAVIGATION_ERRORS:
        if marker in message:
            return f"Could not load the page ({marker})."
    if len(message) > 300:
        message = message[:297] + "..."
    return f"Browser error: {message}"


def _normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        raise BrowserError("A URL is required.")
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BrowserError("Only http:// and https:// URLs can be opened in the browser.")
    return raw


class _PageState:
    """Owned exclusively by the browser worker thread."""

    def __init__(self, cfg: Config, playwright: Any):
        self.cfg = cfg
        self.pw = playwright
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None

    def get_page(self) -> Any:
        if self.page is not None:
            try:
                if not self.page.is_closed():
                    return self.page
            except Exception:
                pass
        if self.browser is None:
            self.browser = self.pw.chromium.launch(
                headless=bool(self.cfg.browser.headless),
                args=["--disable-dev-shm-usage", "--disable-gpu", "--no-first-run", "--no-default-browser-check"],
            )
        if self.context is None:
            self.context = self.browser.new_context(
                viewport={"width": int(self.cfg.browser.viewport_width), "height": int(self.cfg.browser.viewport_height)},
                locale="en-US",
            )
        self.page = self.context.new_page()
        self.page.set_default_timeout(int(self.cfg.browser.timeout_ms))
        return self.page

    def close(self) -> None:
        for closer in (
            lambda: self.page and not self.page.is_closed() and self.page.close(),
            lambda: self.context and self.context.close(),
            lambda: self.browser and self.browser.close(),
            lambda: self.pw.stop(),
        ):
            try:
                closer()
            except Exception:
                pass
        self.page = self.context = self.browser = None


class BrowserSession:
    def __init__(self, config: Config, screenshots_dir: Path | None = None, logger: logging.Logger | None = None):
        self.config = config
        self.screenshots_dir = Path(screenshots_dir) if screenshots_dir else None
        self.log = logger or logging.getLogger("ibi.browser")
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="ibi-browser")
        self._state: _PageState | None = None
        self._closed = False

    # ------------------------------------------------------------- execution
    def _call(self, action: Callable[[Any], Any], *, extra_timeout: float = 10.0) -> Any:
        if self._closed:
            raise BrowserError("The browser session has been closed.")
        timeout = max(5.0, self.config.browser.timeout_ms / 1000.0) + extra_timeout
        future = self._executor.submit(self._run, action)
        try:
            return future.result(timeout=timeout)
        except _futures.TimeoutError as exc:
            raise BrowserError("The browser action timed out.") from exc
        except BrowserError:
            raise
        except Exception as exc:  # Playwright raises many internal error classes
            raise BrowserError(_friendly_error(exc)) from exc

    def _run(self, action: Callable[[Any], Any]) -> Any:
        if self._state is None:
            try:
                from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
            except ImportError as exc:
                raise BrowserError(
                    'Browser automation needs Playwright: pip install "ibi-assistant[browser]" and then run "python -m playwright install chromium".'
                ) from exc
            self._state = _PageState(self.config, sync_playwright().start())
        page = self._state.get_page()
        return action(page)

    # --------------------------------------------------------------- actions
    def open(self, url: str) -> dict[str, Any]:
        target = _normalize_url(url)

        def action(page: Any) -> dict[str, Any]:
            page.goto(target, wait_until="domcontentloaded")
            return {"url": page.url, "title": page.title()}

        return self._call(action)

    def read(self, url: str | None = None, max_chars: int = 4000) -> dict[str, Any]:
        limit = max(200, min(int(max_chars), VIEWPORT_MAX_CHARS))
        target = _normalize_url(url) if url else None

        def action(page: Any) -> dict[str, Any]:
            if target:
                page.goto(target, wait_until="domcontentloaded")
            elif page.url in ("about:blank", ""):
                raise BrowserError("No page is open yet. Pass a URL or open a page first.")
            from .tools.web import html_to_text

            text = html_to_text(page.content())
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            return {"url": page.url, "title": page.title(), "text": text[:limit], "truncated": len(text) > limit}

        return self._call(action)

    def click(self, selector: str) -> dict[str, Any]:
        sel = (selector or "").strip()
        if not sel:
            raise BrowserError("A CSS selector is required (for example 'button[type=submit]' or link text).")

        def action(page: Any) -> dict[str, Any]:
            page.click(sel)
            page.wait_for_load_state("domcontentloaded")
            return {"url": page.url, "title": page.title(), "clicked": sel}

        return self._call(action)

    def type_text(self, selector: str, text: str, *, submit: bool = False) -> dict[str, Any]:
        sel = (selector or "").strip()
        if not sel:
            raise BrowserError("A CSS selector is required (for example 'input[name=q]').")

        def action(page: Any) -> dict[str, Any]:
            page.fill(sel, text)
            if submit:
                page.press(sel, "Enter")
                page.wait_for_load_state("domcontentloaded")
            return {"url": page.url, "title": page.title(), "typed_into": sel, "submitted": bool(submit)}

        return self._call(action)

    def press(self, key: str) -> dict[str, Any]:
        key = (key or "").strip()
        if not key:
            raise BrowserError("A key name is required (for example 'Enter', 'Escape' or 'Tab').")

        def action(page: Any) -> dict[str, Any]:
            page.keyboard.press(key)
            return {"url": page.url, "title": page.title(), "pressed": key}

        return self._call(action)

    def scroll(self, direction: str = "down", amount: int = 700) -> dict[str, Any]:
        direction = (direction or "down").lower()
        delta = {"down": amount, "up": -amount, "top": -100000, "bottom": 100000}.get(direction)
        if delta is None:
            raise BrowserError("Scroll direction must be one of: down, up, top, bottom.")

        def action(page: Any) -> dict[str, Any]:
            page.mouse.wheel(0, delta)
            return {"url": page.url, "title": page.title(), "scrolled": direction}

        return self._call(action)

    def links(self, limit: int = 30) -> dict[str, Any]:
        cap = max(1, min(int(limit), 100))

        def action(page: Any) -> dict[str, Any]:
            items = page.evaluate(
                """(cap) => Array.from(document.querySelectorAll('a[href]'))
                    .map(a => ({text: (a.innerText || a.textContent || '').trim().slice(0, 120), href: a.href}))
                    .filter(x => x.href && x.href.startsWith('http'))
                    .slice(0, cap)""",
                cap,
            )
            return {"url": page.url, "title": page.title(), "links": items}

        return self._call(action)

    def screenshot(self, path: Path | None = None) -> dict[str, Any]:
        if path is None:
            if self.screenshots_dir is None:
                raise BrowserError("No screenshot folder is configured.")
            stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            path = self.screenshots_dir / f"browser_{stamp}.png"
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        def action(page: Any) -> dict[str, Any]:
            page.screenshot(path=str(path), full_page=False)
            return {"url": page.url, "title": page.title(), "path": str(path)}

        return self._call(action)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._state is not None:
            try:
                self._executor.submit(self._state.close).result(timeout=10)
            except Exception:
                pass
            self._state = None
        self._executor.shutdown(wait=False)
