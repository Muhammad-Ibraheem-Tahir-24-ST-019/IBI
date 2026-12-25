"""Agent: conversation orchestration with deterministic fast-path, RAG context and tool calling."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from ..config import Config
from ..db import Database
from ..events import EventBus
from ..providers import ChatReply, ProviderError, ProviderRegistry
from ..security.permissions import PermissionManager
from .prompts import build_history, rag_context_block, system_prompt
from .router import Router
from .tools import ToolContext, ToolRegistry, describe_call

MAX_TOOL_CALLS_PER_STEP = 2


@dataclass
class AgentResponse:
    conversation_id: str
    message: dict[str, Any]
    approval: dict[str, Any] | None = None
    provider: str = ""
    model: str = ""
    used_router: bool = False
    used_tools: list[str] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "message": self.message,
            "approval": self.approval,
            "provider": self.provider,
            "model": self.model,
            "used_router": self.used_router,
            "used_tools": self.used_tools,
            "duration_ms": self.duration_ms,
        }


class Agent:
    def __init__(
        self,
        config: Config,
        db: Database,
        registry: ToolRegistry,
        providers: ProviderRegistry,
        permissions: PermissionManager,
        bus: EventBus,
        services: Any = None,
        logger: logging.Logger | None = None,
    ):
        self.config = config
        self.db = db
        self.registry = registry
        self.providers = providers
        self.permissions = permissions
        self.bus = bus
        self.services = services
        self.log = logger or logging.getLogger("ibi.agent")
        self.router = Router(available=lambda name: self.registry.get(name) is not None)

    # ----------------------------------------------------------------- public
    def handle(
        self,
        conversation_id: str | None,
        text: str,
        *,
        use_router: bool = True,
        use_rag: bool = True,
    ) -> AgentResponse:
        user_text = (text or "").strip()
        if not user_text:
            raise ValueError("Message must not be empty.")
        if len(user_text) > 20_000:
            raise ValueError("Message is too long (max 20,000 characters).")
        started = time.perf_counter()
        conv = self.db.ensure_conversation(conversation_id)
        cid = conv["id"]
        self.db.add_message(cid, "user", user_text)
        ctx = ToolContext(
            config=self.config,
            db=self.db,
            permissions=self.permissions,
            bus=self.bus,
            services=self.services,
            conversation_id=cid,
            logger=logging.getLogger("ibi.agent"),
        )
        if use_router:
            response = self._try_router(cid, user_text, ctx, started)
            if response is not None:
                return response
        return self._run_llm(cid, user_text, ctx, started, use_rag=use_rag)

    # ---------------------------------------------------------------- helpers
    def _elapsed_ms(self, started: float) -> int:
        return int((time.perf_counter() - started) * 1000)

    def _approval_message(
        self, task: dict[str, Any], used_tools: list[str], started: float, *, used_router: bool = False
    ) -> AgentResponse:
        desc = task.get("description") or task.get("tool", "")
        content = f"Approval needed before I can run `{desc}`."
        meta = {
            "kind": "approval",
            "approval": task,
            "used_router": used_router,
            "used_tools": used_tools,
            "duration_ms": self._elapsed_ms(started),
        }
        message = self.db.add_message(task["conversation_id"], "assistant", content, meta=meta)
        self.bus.publish("message.created", {"conversation_id": task["conversation_id"], "message": message})
        return AgentResponse(
            conversation_id=task["conversation_id"],
            message=message,
            approval=task,
            provider="router" if used_router else self.config.model.provider,
            model="" if used_router else self.config.model.name,
            used_router=used_router,
            used_tools=used_tools,
            duration_ms=meta["duration_ms"],
        )

    def _request_approval(
        self, cid: str, tool: str, args: dict[str, Any], used_tools: list[str], started: float, *, used_router: bool = False
    ) -> AgentResponse:
        spec = self.registry.get(tool)
        description = describe_call(spec, args) if spec else tool
        tasks = getattr(self.services, "tasks", None)
        if tasks is None:
            # Should not happen in a wired app; fail safe without executing.
            content = f"I can't run `{description}` because the approval queue is unavailable."
            message = self.db.add_message(cid, "assistant", content, meta={"kind": "error", "tool": tool})
            return AgentResponse(conversation_id=cid, message=message, duration_ms=self._elapsed_ms(started))
        task = tasks.create_approval(tool, args, conversation_id=cid, description=description)
        return self._approval_message(task, used_tools, started, used_router=used_router)

    # ----------------------------------------------------------------- router
    def _try_router(self, cid: str, text: str, ctx: ToolContext, started: float) -> AgentResponse | None:
        route = self.router.route(text)
        if route is None:
            return None
        result = self.registry.execute(route.tool, route.args, ctx)
        if result.decision == "approval_required":
            return self._request_approval(cid, route.tool, route.args, [route.tool], started, used_router=True)
        if result.ok:
            content = route.reply or result.output or "Done."
            ok = True
        elif result.decision == "denied":
            content = f"I can't do that: {result.error}"
            ok = False
        else:
            content = f"Sorry, that didn't work: {result.error}"
            ok = False
        meta = {
            "kind": "router",
            "rule": route.rule,
            "tool": route.tool,
            "used_router": True,
            "used_tools": [route.tool],
            "ok": ok,
            "duration_ms": self._elapsed_ms(started),
        }
        message = self.db.add_message(cid, "assistant", content, meta=meta)
        self.bus.publish("message.created", {"conversation_id": cid, "message": message})
        return AgentResponse(
            conversation_id=cid,
            message=message,
            provider="router",
            model="",
            used_router=True,
            used_tools=[route.tool],
            duration_ms=meta["duration_ms"],
        )

    # -------------------------------------------------------------------- LLM
    def _run_llm(self, cid: str, text: str, ctx: ToolContext, started: float, *, use_rag: bool) -> AgentResponse:
        provider, model = self.providers.active()
        history_rows = self.db.list_messages(cid, limit=max(self.config.model.max_history_messages * 2 + 2, 12))
        history = build_history(
            history_rows,
            max_messages=self.config.model.max_history_messages,
            max_chars=self.config.model.max_history_chars,
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt(self.config)}]
        rag_hits: list[dict[str, Any]] = []
        if (
            use_rag
            and self.config.rag.enabled
            and self.config.rag.auto_context
            and self.services is not None
            and getattr(self.services, "rag", None) is not None
        ):
            try:
                rag_hits = self.services.rag.search(text, k=min(3, self.config.rag.top_k))
                block = rag_context_block(rag_hits)
                if block:
                    messages.append({"role": "system", "content": block})
            except Exception as exc:
                self.log.warning("Document context retrieval failed: %s", exc)
        messages.extend(history)

        specs = self.registry.select(text, max_tools=self.config.model.max_tools_per_prompt)
        tools_payload = [t.to_llm() for t in specs] if specs else None
        allowed = {t.name for t in specs}
        max_steps = max(0, int(self.config.model.max_tool_steps))
        used_tools: list[str] = []
        final_text = ""
        error_text = ""
        reply: ChatReply | None = None

        for step in range(max_steps + 1):
            try:
                reply = provider.chat(
                    messages,
                    model=model,
                    tools=tools_payload if tools_payload else None,
                    temperature=self.config.model.temperature,
                    max_tokens=self.config.model.num_predict,
                )
            except ProviderError as exc:
                error_text = str(exc)
                self.log.warning("Provider error: %s", exc)
                reply = None
                break
            if reply.tool_calls and specs and step < max_steps:
                calls = reply.tool_calls[:MAX_TOOL_CALLS_PER_STEP]
                messages.append(
                    {
                        "role": "assistant",
                        "content": reply.content or "",
                        "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in calls],
                    }
                )
                for call in calls:
                    if call.name not in allowed:
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call.id,
                                "name": call.name,
                                "content": f"Error: tool '{call.name}' is not available.",
                            }
                        )
                        continue
                    result = self.registry.execute(call.name, call.arguments, ctx)
                    if result.decision == "approval_required":
                        return self._request_approval(cid, call.name, call.arguments, [*used_tools, call.name], started)
                    used_tools.append(call.name)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "name": call.name,
                            "content": result.text(3000),
                        }
                    )
                continue
            if reply.tool_calls and not specs:
                # Model tried to call tools that were not offered; treat content as the answer.
                final_text = (reply.content or "").strip()
                break
            if reply.tool_calls and step >= max_steps:
                final_text = (reply.content or "").strip() or "I stopped after reaching the tool-call limit for one message."
                break
            final_text = (reply.content or "").strip()
            break

        error_flag = False
        if not final_text:
            error_flag = True
            if error_text:
                final_text = f"I couldn't get a response from the model: {error_text}"
            else:
                final_text = "The model returned an empty response. Try rephrasing, or check `ibi doctor`."

        sources = [
            {
                "n": i,
                "title": h.get("title") or h.get("source", ""),
                "source": h.get("source", ""),
                "heading": h.get("heading", ""),
            }
            for i, h in enumerate(rag_hits, start=1)
        ]
        meta = {
            "kind": "llm",
            "provider": provider.name,
            "model": model,
            "used_router": False,
            "used_tools": used_tools,
            "sources": sources,
            "error": error_flag,
            "duration_ms": self._elapsed_ms(started),
            "usage": dict(reply.usage) if reply is not None else {},
        }
        message = self.db.add_message(cid, "assistant", final_text, meta=meta)
        self.bus.publish("message.created", {"conversation_id": cid, "message": message})
        return AgentResponse(
            conversation_id=cid,
            message=message,
            provider=provider.name,
            model=model,
            used_router=False,
            used_tools=used_tools,
            duration_ms=meta["duration_ms"],
        )
