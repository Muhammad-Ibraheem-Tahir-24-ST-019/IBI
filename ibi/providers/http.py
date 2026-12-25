"""Minimal JSON-over-HTTP helper built on the standard library."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..logging_setup import redact


class HttpJsonError(RuntimeError):
    def __init__(self, status: int, body: str, url: str = ""):
        self.status = status
        self.body = body
        self.url = url
        super().__init__(f"HTTP {status} from {url}: {redact(body)[:300]}")


_LOOPBACK = ("localhost", "127.0.0.1", "::1", "0.0.0.0")  # nosec B104  # noqa: S104 - comparison set, not a bind


def _is_loopback_host(host: str) -> bool:
    return host in _LOOPBACK or host.startswith("127.")


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def is_loopback_url(url: str) -> bool:
    return _is_loopback_host(host_of(url))


def request_json(
    url: str,
    *,
    method: str = "GET",
    payload: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_bytes: int = 10_000_000,
    opener: urllib.request.OpenerDirector | None = None,
) -> Any:
    """Perform an HTTP request and decode a JSON response.

    Raises ``HttpJsonError`` for HTTP error statuses and ``ConnectionError`` for
    network failures so callers can produce friendly messages.
    """
    data = None
    hdrs = {"Accept": "application/json", "User-Agent": "IBI-Assistant/0.1"}
    if headers:
        hdrs.update(headers)
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)  # noqa: S310 - scheme validated before the call
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise HttpJsonError(413, "response too large", url)
            text = raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4000).decode("utf-8", errors="replace")
        except Exception:
            body = ""
        raise HttpJsonError(exc.code, body, url) from exc
    except TimeoutError as exc:
        raise ConnectionError(f"Request to {url} timed out after {timeout:g}s.") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise ConnectionError(f"Request to {url} timed out after {timeout:g}s.") from exc
        raise ConnectionError(f"Could not reach {url}: {reason}") from exc
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HttpJsonError(502, f"Invalid JSON response: {text[:200]}", url) from exc
