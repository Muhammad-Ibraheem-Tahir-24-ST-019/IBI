"""Permission policies for tool execution.

Every tool belongs to a category (``desktop``, ``terminal``, ``files_write`` …)
with a policy of ``allow``, ``ask`` or ``deny``. Destructive or externally
visible actions default to ``ask``: the tool call is parked in the task queue
until the user approves or denies it.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import PERMISSION_LEVELS, Config


@dataclass(frozen=True)
class Decision:
    decision: str  # "allow" | "ask" | "deny"
    reason: str = ""
    policy: str = ""

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"


class PermissionManager:
    def __init__(self, config: Config):
        self.config = config

    def policy_for(self, tool_name: str, category: str, risk: str = "confirm") -> str:
        overrides = self.config.permissions.overrides
        if tool_name in overrides and overrides[tool_name] in PERMISSION_LEVELS:
            return overrides[tool_name]
        policy = self.config.permissions.policies.get(category)
        if policy not in PERMISSION_LEVELS:
            policy = "ask" if risk == "confirm" else "allow"
        return policy

    def decide(
        self,
        tool_name: str,
        category: str,
        risk: str = "confirm",
        *,
        approved: bool = False,
        hard_deny_reason: str = "",
    ) -> Decision:
        if hard_deny_reason:
            return Decision("deny", hard_deny_reason, "blocked")
        policy = self.policy_for(tool_name, category, risk)
        if policy == "deny":
            return Decision("deny", f"'{category}' actions are disabled in Settings → Permissions.", policy)
        if policy == "allow":
            return Decision("allow", "allowed by policy", policy)
        if approved:
            return Decision("allow", "approved by you", policy)
        return Decision("ask", "This action needs your approval.", policy)

    def summary(self) -> dict:
        return {
            "policies": dict(self.config.permissions.policies),
            "overrides": dict(self.config.permissions.overrides),
        }
