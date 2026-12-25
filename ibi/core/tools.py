"""Tool registry: typed tool definitions, argument validation, permission checks, execution log."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from ..config import Config
from ..db import Database
from ..events import EventBus
from ..logging_setup import redact
from ..security.permissions import PermissionManager

TOOL_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{1,60}$")


class TaskCancelled(Exception):
    """Raised by tool handlers when the user cancels a running task."""


@dataclass
class ToolContext:
    config: Config
    db: Database
    permissions: PermissionManager
    bus: EventBus
    services: Any = None
    conversation_id: str | None = None
    task_id: str | None = None
    approved: bool = False
    cancel_event: threading.Event | None = None
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("ibi.tools"))

    @property
    def paths(self) -> Any:
        """IBI's on-disk locations (same object plugins get as ``PluginContext.paths``)."""
        return getattr(self.services, "paths", None)

    def check_cancel(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise TaskCancelled("Task cancelled by user.")


@dataclass
class ApprovalRequest:
    task_id: str
    tool: str
    args: dict[str, Any]
    description: str
    category: str
    risk: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "tool": self.tool,
            "args": self.args,
            "description": self.description,
            "category": self.category,
            "risk": self.risk,
        }


@dataclass
class ToolResult:
    ok: bool
    output: str = ""
    data: Any = None
    error: str = ""
    decision: str = ""  # "executed" | "approval_required" | "denied" | "invalid" | "failed"
    approval: ApprovalRequest | None = None
    duration_ms: int = 0

    def text(self, limit: int = 4000) -> str:
        if self.ok:
            out = self.output or ""
        else:
            out = f"Error: {self.error or 'tool failed'}"
        if len(out) > limit:
            out = out[: limit - 20] + "\n…[truncated]"
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "decision": self.decision,
            "approval": self.approval.to_dict() if self.approval else None,
            "duration_ms": self.duration_ms,
        }


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any], ToolContext], Any]
    category: str = "system"
    risk: str = "safe"  # "safe" (read-only) | "confirm" (acts on the world)
    source: str = "builtin"  # "builtin" | "mcp:<server>" | "plugin:<name>"
    keywords: tuple[str, ...] = ()
    validator: Callable[[dict[str, Any]], str | None] | None = None

    def validate_args(self, args: dict[str, Any]) -> str | None:
        if not isinstance(args, dict):
            return "arguments must be an object"
        schema = self.parameters or {}
        required = schema.get("required") or []
        for key in required:
            if key not in args or args[key] is None:
                return f"missing required argument '{key}'"
        props = schema.get("properties") or {}
        for key, value in args.items():
            if key not in props:
                return f"unexpected argument '{key}'"
            spec = props[key] or {}
            err = _check_type(key, value, spec)
            if err:
                return err
        return None

    def to_llm(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "risk": self.risk,
            "source": self.source,
            "parameters": self.parameters,
        }


def _check_type(key: str, value: Any, spec: dict[str, Any]) -> str | None:
    expected = spec.get("type")
    if expected == "string":
        if not isinstance(value, str):
            return f"argument '{key}' must be a string"
        if len(value) > 100_000:
            return f"argument '{key}' is too long"
    elif expected == "integer":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not value.is_integer()):
            return f"argument '{key}' must be an integer"
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"argument '{key}' must be a number"
    elif expected == "boolean":
        if not isinstance(value, bool):
            return f"argument '{key}' must be true or false"
    elif expected == "array":
        if not isinstance(value, list):
            return f"argument '{key}' must be a list"
        items = spec.get("items") or {}
        for item in value:
            if items:
                err = _check_type(key, item, items)
                if err:
                    return err
    elif expected == "object" and not isinstance(value, dict):
        return f"argument '{key}' must be an object"
    if "enum" in spec and value not in spec["enum"]:
        return f"argument '{key}' must be one of {spec['enum']}"
    if isinstance(value, str) and "maxLength" in spec and len(value) > int(spec["maxLength"]):
        return f"argument '{key}' is too long"
    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in spec and value < spec["minimum"]:
            return f"argument '{key}' must be >= {spec['minimum']}"
        if "maximum" in spec and value > spec["maximum"]:
            return f"argument '{key}' must be <= {spec['maximum']}"
    return None


def describe_call(spec: ToolSpec, args: dict[str, Any]) -> str:
    parts = []
    for key, value in args.items():
        rendered = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        if len(rendered) > 80:
            rendered = rendered[:77] + "..."
        parts.append(f"{key}={rendered}")
    text = f"{spec.name}({', '.join(parts)})"
    return text[:240]


def args_summary(args: dict[str, Any]) -> str:
    try:
        return json.dumps(args, ensure_ascii=False, sort_keys=True)[:280]
    except Exception:
        return str(args)[:280]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._lock = threading.RLock()

    def register(self, spec: ToolSpec, *, replace: bool = False) -> None:
        if not TOOL_NAME_RE.match(spec.name or ""):
            raise ValueError(f"invalid tool name: {spec.name!r}")
        if not isinstance(spec.parameters, dict) or spec.parameters.get("type") != "object":
            raise ValueError(f"tool '{spec.name}' must use an object JSON schema")
        with self._lock:
            if spec.name in self._tools and not replace:
                raise ValueError(f"tool '{spec.name}' is already registered")
            self._tools[spec.name] = spec

    def unregister(self, name: str) -> bool:
        with self._lock:
            return self._tools.pop(name, None) is not None

    def unregister_source(self, source: str) -> int:
        with self._lock:
            names = [n for n, t in self._tools.items() if t.source == source]
            for n in names:
                del self._tools[n]
            return len(names)

    def get(self, name: str) -> ToolSpec | None:
        with self._lock:
            return self._tools.get(name)

    def all(self) -> list[ToolSpec]:
        with self._lock:
            return [self._tools[k] for k in sorted(self._tools)]

    def names(self) -> list[str]:
        with self._lock:
            return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [t.to_dict() for t in self.all()]

    # ------------------------------------------------------------- selection
    def select(self, text: str, max_tools: int = 8, base: Iterable[str] = ()) -> list[ToolSpec]:
        """Pick the most relevant tools for a user message to keep prompts small on slow hardware."""
        if max_tools <= 0:
            return []
        with self._lock:
            tools = list(self._tools.values())
        if len(tools) <= max_tools:
            return tools
        words = set(re.findall(r"[a-z0-9_]{3,}", (text or "").lower()))
        scored: list[tuple[float, str, ToolSpec]] = []
        for spec in tools:
            score = 0.0
            name_parts = set(spec.name.lower().split("_"))
            score += 3.0 * len(words & name_parts)
            score += 2.5 * len(words & {k.lower() for k in spec.keywords})
            desc_words = set(re.findall(r"[a-z0-9_]{4,}", spec.description.lower()))
            score += 1.0 * len(words & desc_words)
            if score > 0:
                scored.append((score, spec.name, spec))
        scored.sort(key=lambda t: (-t[0], t[1]))
        chosen = [t[2] for t in scored[:max_tools]]
        chosen_names = {t.name for t in chosen}
        for name in base:
            if len(chosen) >= max_tools:
                break
            if name not in chosen_names and name in self._tools:
                chosen.append(self._tools[name])
                chosen_names.add(name)
        return chosen

    # ------------------------------------------------------------- execution
    def execute(
        self,
        name: str,
        args: dict[str, Any] | None,
        ctx: ToolContext,
        *,
        approved: bool = False,
    ) -> ToolResult:
        spec = self.get(name)
        if spec is None:
            return ToolResult(ok=False, error=f"Unknown tool '{name}'.", decision="invalid")
        args = args if isinstance(args, dict) else {}
        err = spec.validate_args(args)
        if err:
            return ToolResult(ok=False, error=f"Invalid arguments for {name}: {err}", decision="invalid")
        hard_deny = ""
        if spec.validator is not None:
            try:
                hard_deny = spec.validator(args) or ""
            except Exception as exc:  # validator failure must fail closed
                hard_deny = f"Argument check failed: {exc}"
        decision = ctx.permissions.decide(
            spec.name,
            spec.category,
            spec.risk,
            approved=approved or ctx.approved,
            hard_deny_reason=hard_deny,
        )
        if decision.decision == "deny":
            ctx.logger.info("Tool %s denied: %s", name, decision.reason)
            ctx.db.add_execution(name, "denied", 0, task_id=ctx.task_id, args_summary=args_summary(args), error=decision.reason)
            return ToolResult(ok=False, error=decision.reason, decision="denied")
        if decision.decision == "ask":
            return ToolResult(ok=False, decision="approval_required", error="approval required")

        started = time.perf_counter()
        try:
            ctx.logger.info("Executing tool %s", describe_call(spec, args))
            raw = spec.handler(args, ctx)
            result = _normalize_result(raw)
        except TaskCancelled as exc:
            elapsed = int((time.perf_counter() - started) * 1000)
            ctx.db.add_execution(name, "cancelled", elapsed, task_id=ctx.task_id, args_summary=args_summary(args), error=str(exc))
            return ToolResult(ok=False, error=str(exc), decision="failed", duration_ms=elapsed)
        except Exception as exc:  # tool failures are reported, never crash the caller
            elapsed = int((time.perf_counter() - started) * 1000)
            message = redact(str(exc)) or exc.__class__.__name__
            ctx.logger.warning("Tool %s failed: %s", name, message)
            ctx.db.add_execution(name, "error", elapsed, task_id=ctx.task_id, args_summary=args_summary(args), error=message)
            return ToolResult(ok=False, error=message, decision="failed", duration_ms=elapsed)
        elapsed = int((time.perf_counter() - started) * 1000)
        result.duration_ms = elapsed
        result.decision = "executed" if result.ok else "failed"
        result.output = redact(result.output)[:60_000]
        result.error = redact(result.error)[:1000]
        ctx.db.add_execution(
            name,
            "ok" if result.ok else "error",
            elapsed,
            task_id=ctx.task_id,
            args_summary=args_summary(args),
            error=result.error,
        )
        return result


def _normalize_result(raw: Any) -> ToolResult:
    if isinstance(raw, ToolResult):
        return raw
    if raw is None:
        return ToolResult(ok=True, output="Done.")
    if isinstance(raw, str):
        return ToolResult(ok=True, output=raw)
    if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[0], bool):
        ok, msg = raw
        return ToolResult(ok=ok, output=str(msg) if ok else "", error="" if ok else str(msg))
    if isinstance(raw, dict) and "ok" in raw and isinstance(raw["ok"], bool):
        ok = bool(raw["ok"])
        out = raw.get("output") or raw.get("message") or raw.get("error") or ""
        return ToolResult(ok=ok, output=str(out) if ok else "", error=str(raw.get("error", "")) if not ok else "", data=raw)
    try:
        text = json.dumps(raw, ensure_ascii=False, indent=2) if isinstance(raw, (dict, list)) else str(raw)
    except Exception:
        text = str(raw)
    return ToolResult(ok=True, output=text, data=raw)
