"""会话隔离——为每个 Agent 分配隔离的执行环境与资源配额。"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from ether_ai.governance.contracts import AgentIdentity


@dataclass
class Session:
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    agent: AgentIdentity | None = None
    active: bool = False
    created_at: float = field(default_factory=time.time)
    tool_call_count: int = 0
    total_cost_usd: float = 0.0
    max_cost_usd: float = 10.0
    max_tool_calls: int = 200
class SessionManager:
    def __init__(self):
        self._sessions: dict[str, Session] = {}
    def create(self, agent: AgentIdentity) -> Session:
        agent.assign_ring()
        s = Session(agent=agent, active=True)
        self._sessions[s.session_id] = s
        return s
    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)
    def record_call(self, session_id: str, cost: float = 0.0) -> bool:
        """记录一次工具调用。返回 False 表示超出配额。"""
        s = self._sessions.get(session_id)
        if not s or not s.active:
            return False
        s.tool_call_count += 1
        s.total_cost_usd += cost
        if s.tool_call_count > s.max_tool_calls:
            return False
        return s.total_cost_usd <= s.max_cost_usd
    def terminate(self, session_id: str) -> None:
        s = self._sessions.get(session_id)
        if s:
            s.active = False
    def stats(self) -> dict:
        return {            "total": len(self._sessions),            "active": sum(1 for s in self._sessions.values() if s.active),        }