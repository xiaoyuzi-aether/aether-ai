"""治理 SDK — 可独立调用，不绑定 AgentKernel。

外部 Agent 运行时可通过 GovernanceSDK 复用 AETHER 的策略、审计、
审批、熔断、结算等治理能力。
"""
from __future__ import annotations

from ether_ai.governance.contracts import AgentIdentity, Decision, ToolCall
from ether_ai.governance.governance_middleware import GovernanceMiddleware


class GovernanceSDK:
    def __init__(self, middleware: GovernanceMiddleware | None = None, **kwargs):
        self._mw = middleware or GovernanceMiddleware(**kwargs)

    @property
    def middleware(self) -> GovernanceMiddleware:
        return self._mw

    def guard_before(self, actor_id: str, tool: str,
                     params: dict | None = None,
                     trust_score: float = 0.5) -> Decision:
        agent = AgentIdentity(agent_id=actor_id, trust_score=trust_score)
        call = ToolCall(tool_name=tool, params=params or {})
        return self._mw.before_tool_call(call, agent).decision

    def guard_after(self, actor_id: str, tool: str, result: str,
                    trust_score: float = 0.5) -> None:
        agent = AgentIdentity(agent_id=actor_id, trust_score=trust_score)
        self._mw.after_tool_call(ToolCall(tool_name=tool), result, agent)

    def verify_chain(self) -> tuple[bool, str]:
        return self._mw.verify_audit()

    def capabilities(self) -> dict:
        return {
            "version": "0.4.0",
            "modules": [
                "policy", "audit", "kill_switch", "sessions",
                "settlement", "a2a", "ontology", "energy",
            ],
            "decisions": [d.value for d in Decision],
        }
