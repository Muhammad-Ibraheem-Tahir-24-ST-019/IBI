"""Core agent orchestration."""

from .agent import Agent, AgentResponse
from .prompts import build_history, rag_context_block, system_prompt
from .router import Route, Router
from .tasks import TaskQueue
from .tools import (
    ApprovalRequest,
    TaskCancelled,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    describe_call,
)

__all__ = [
    "Agent",
    "AgentResponse",
    "ApprovalRequest",
    "Route",
    "Router",
    "TaskCancelled",
    "TaskQueue",
    "ToolContext",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "build_history",
    "describe_call",
    "rag_context_block",
    "system_prompt",
]
