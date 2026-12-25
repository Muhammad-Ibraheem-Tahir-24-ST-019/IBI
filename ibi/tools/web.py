"""Web tools: DuckDuckGo search, SSRF-guarded page fetching, weather."""

from __future__ import annotations

import html as html_lib
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..core.tools import ToolContext, ToolRegistry, ToolSpec


class WebError(RuntimeError):
    """A web request failed or was blocked."""


# ------------------------------------------------------------------ SSRF guard
def validate_public_url(url: str, allow_localhost: bool = False) -> urllib.parse.ParseResult:
    """Reject non-http(s) URLs and hosts that resolve to private/local addresses."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise WebError("Only http:// and https:// URLs are supported.")
    if not parsed.hostname:
        raise WebError("The URL is missing a host name.")
    if parsed.username or parsed.password:
        raise WebError("URLs containing embedded credentials are not allowed.")
    host = parsed.hostname
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise WebError(f"Invalid port in URL: {exc}") from exc
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise WebError(f"Could not resolve host '{host}'.") from exc
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if allow_localhost and ip.is_loopback:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise WebError(
                f"Blocked request to private or local address ({host} -> {ip}). "
                "If this is intentional, enable web.allow_localhost in settings."
            )
    return parsed


def _guarded_opener(allow_localhost: bool) -> urllib.request.OpenerDirector:
    class _GuardedRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            validate_public_url(newurl, allow_localhost=allow_localhost)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return urllib.request.build_opener(_GuardedRedirect())


def fetch_url(
    url: str,
    *,
    timeout: float = 12.0,
    max_bytes: int = 500_000,
    allow_localhost: bool = False,
    user_agent: str = "IBI-Assistant/0.1 (+local)",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[str, str, str, bool]:
    """Fetch a URL with redirect + SSRF validation. Returns (final_url, content_type, text, truncated)."""
    validate_public_url(url, allow_localhost=allow_localhost)
    req_headers = {"User-Agent": user_agent, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)
    request = urllib.request.Request(url, data=data, headers=req_headers)  # noqa: S310 - scheme allow-listed in _guarded_opener
    opener = _guarded_opener(allow_localhost)
    try:
        with opener.open(request, timeout=timeout) as resp:
            final_url = resp.geturl()
            content_type = resp.headers.get_content_type() if resp.headers.get("Content-Type") else ""
            charset = resp.headers.get_content_charset() or "utf-8"
            raw = resp.read(max_bytes + 1)
    except WebError:
        raise
    except urllib.error.HTTPError as exc:
        raise WebError(f"The server returned HTTP {exc.code} ({exc.reason}).") from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        raise WebError(f"Could not reach {url}: {reason}") from exc
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode(charset, errors="replace")
    return final_url, content_type, text, truncated


# ------------------------------------------------------------------- HTML/DDG
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|br|li|ul|ol|tr|td|th|table|h[1-6]|section|article|header|footer|nav|aside|main|"
    r"blockquote|pre|hr|form|figure|figcaption|dt|dd|dl)\b[^>]*>",
    re.I,
)


def html_to_text(markup: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript|svg|template|head)\b.*?</\1\s*>", " ", markup)
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _strip_tags(fragment: str) -> str:
    text = re.sub(r"(?s)<[^>]+>", " ", fragment or "")
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


_DDG_LINK_RE = re.compile(r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.I | re.S)
_DDG_LITE_RE = re.compile(r'<a[^>]*href="([^"]+)"[^>]*class=["\'][^"\']*result-link[^"\']*["\'][^>]*>(.*?)</a>', re.I | re.S)


def _resolve_ddg_url(href: str) -> str:
    href = html_lib.unescape(href or "").strip()
    if href.startswith("//"):
        href = "https:" + href
    if "duckduckgo.com/l/" in href:
        query = urllib.parse.urlparse(href).query
        target = urllib.parse.parse_qs(query).get("uddg")
        if target:
            href = urllib.parse.unquote(target[0])
    return href if href.startswith(("http://", "https://")) else ""


def parse_ddg_results(markup: str, max_results: int = 5) -> list[dict[str, str]]:
    """Parse DuckDuckGo HTML (or lite) result pages into title/url/snippet dicts."""
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    matches = list(_DDG_LINK_RE.finditer(markup))
    if not matches:
        matches = list(_DDG_LITE_RE.finditer(markup))
    for i, match in enumerate(matches):
        if len(results) >= max_results:
            break
        url = _resolve_ddg_url(match.group(1))
        if not url or url in seen:
            continue
        title = _strip_tags(match.group(2)) or url
        end = matches[i + 1].start() if i + 1 < len(matches) else len(markup)
        window = markup[match.end() : end]
        snip = re.search(
            r'class=["\'][^"\']*(?:result__snippet|result-snippet)[^"\']*["\'][^>]*>(.*?)</(?:a|div|span|td)>',
            window,
            re.I | re.S,
        )
        snippet = _strip_tags(snip.group(1))[:400] if snip else ""
        seen.add(url)
        results.append({"title": title[:200], "url": url, "snippet": snippet})
    return results


def duckduckgo_search(
    query: str,
    *,
    timeout: float = 12.0,
    max_results: int = 5,
    user_agent: str = "IBI-Assistant/0.1 (+local)",
    allow_localhost: bool = False,
) -> list[dict[str, str]]:
    q = (query or "").strip()
    if not q:
        raise WebError("Search query is empty.")
    body = urllib.parse.urlencode({"q": q, "kl": "wt-wt"}).encode("utf-8")
    try:
        _, _, markup, _ = fetch_url(
            "https://html.duckduckgo.com/html/",
            timeout=timeout,
            max_bytes=1_500_000,
            allow_localhost=allow_localhost,
            user_agent=user_agent,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": "https://html.duckduckgo.com/",
            },
        )
    except WebError as exc:
        raise WebError(f"Web search failed: {exc}") from exc
    results = parse_ddg_results(markup, max_results)
    if results:
        return results
    # Retry against the lite endpoint, which some networks can reach when /html/ is blocked.
    lite_url = "https://lite.duckduckgo.com/lite/?q=" + urllib.parse.quote_plus(q)
    try:
        _, _, markup, _ = fetch_url(
            lite_url,
            timeout=timeout,
            max_bytes=1_500_000,
            allow_localhost=allow_localhost,
            user_agent=user_agent,
        )
    except WebError as exc:
        raise WebError(f"Web search failed: {exc}") from exc
    return parse_ddg_results(markup, max_results)


_WEATHER_URL = "https://wttr.in/{location}?format=%l:+%C,+%t+(feels+like+%f),+humidity+%h,+wind+%w&m"


def weather(city: str, *, timeout: float = 12.0, allow_localhost: bool = False) -> str:
    location = urllib.parse.quote((city or "").strip(), safe="")
    url = _WEATHER_URL.format(location=location)
    try:
        _, _, text, _ = fetch_url(url, timeout=timeout, max_bytes=20_000, allow_localhost=allow_localhost)
    except WebError as exc:
        raise WebError(f"Weather lookup failed: {exc}") from exc
    text = re.sub(r"\s+", " ", text).strip()
    if not text or text.lower().startswith(("unknown location", "<!doctype", "<html")):
        raise WebError(f"I couldn't find weather information for '{city}'.")
    return text


# ----------------------------------------------------------------------- tools
def _web_search(args: dict[str, Any], ctx: ToolContext) -> str:
    if not ctx.config.web.enabled:
        raise WebError("Web access is disabled in settings.")
    results = duckduckgo_search(
        args["query"],
        timeout=ctx.config.web.timeout_sec,
        max_results=int(args.get("max_results") or 5),
        user_agent=ctx.config.web.user_agent,
        allow_localhost=ctx.config.web.allow_localhost,
    )
    if not results:
        return "No search results were found."
    lines = []
    for i, item in enumerate(results, 1):
        block = f"{i}. {item['title']}\n   {item['url']}"
        if item["snippet"]:
            block += f"\n   {item['snippet']}"
        lines.append(block)
    return "\n".join(lines)


def _web_fetch(args: dict[str, Any], ctx: ToolContext) -> str:
    if not ctx.config.web.enabled:
        raise WebError("Web access is disabled in settings.")
    cfg = ctx.config.web
    limit = int(args.get("max_chars") or cfg.max_chars)
    final_url, content_type, text, truncated = fetch_url(
        args["url"],
        timeout=cfg.timeout_sec,
        max_bytes=1_500_000,
        allow_localhost=cfg.allow_localhost,
        user_agent=cfg.user_agent,
    )
    if "html" in content_type or re.search(r"(?i)<(html|body|div|p)\b", text[:2000]):
        text = html_to_text(text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return f"Source: {final_url}\n\n(The page contained no readable text.)"
    clipped = len(text) > limit
    text = text[:limit]
    suffix = "…[truncated]" if clipped or truncated else ""
    return f"Source: {final_url}\n\n{text}{suffix}"


def _weather_get(args: dict[str, Any], ctx: ToolContext) -> str:
    if not ctx.config.web.enabled:
        raise WebError("Web access is disabled in settings.")
    city = (args.get("city") or "").strip()
    return weather(city, timeout=ctx.config.web.timeout_sec, allow_localhost=ctx.config.web.allow_localhost)


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="web_search",
            description="Search the web with DuckDuckGo and return the top results with titles, links and snippets.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 400},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
            },
            handler=_web_search,
            category="web",
            risk="safe",
            keywords=("search", "web", "google", "internet", "online", "lookup", "find", "news", "duckduckgo"),
        )
    )
    registry.register(
        ToolSpec(
            name="web_fetch",
            description="Download a web page (or text/JSON resource), strip the HTML and return its readable text.",
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "maxLength": 2048},
                    "max_chars": {"type": "integer", "minimum": 200, "maximum": 20000},
                },
                "required": ["url"],
            },
            handler=_web_fetch,
            category="web",
            risk="safe",
            keywords=("fetch", "url", "page", "website", "read", "http", "link", "summarize", "article"),
        )
    )
    registry.register(
        ToolSpec(
            name="weather_get",
            description="Get the current weather for a city (or the user's approximate location when city is omitted).",
            parameters={
                "type": "object",
                "properties": {"city": {"type": "string", "maxLength": 120}},
            },
            handler=_weather_get,
            category="web",
            risk="safe",
            keywords=("weather", "temperature", "forecast", "rain", "climate", "hot", "cold", "outside"),
        )
    )
