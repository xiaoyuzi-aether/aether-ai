"""治理契约层——所有治理模块共享的数据契约。设计原则：治理内核不依赖 AETHER 的 agent 模块，只依赖契约。AETHER 内核通过契约调用治理钩子，治理内核通过契约返回决策。"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol


class Decision(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    HOLD_FOR_REVIEW = "hold_for_review"
    REQUIRE_APPROVAL = "require_approval"
class RiskLevel(str, Enum):
    SAFE = "safe"
    SENSITIVE = "sensitive"
    CRITICAL = "critical"
class ExecutionRing(str, Enum):
    """执行环——按信任分数分配权限。"""
    RING_0_PRIVILEGED = "ring_0"   # 系统级，极少授予
    RING_1_TRUSTED = "ring_1"      # 已验证 Agent，可执行敏感操作
    RING_2_STANDARD = "ring_2"     # 默认环，仅安全操作
    RING_3_SANDBOX = "ring_3"      # 新 Agent / 低信任，仅只读
@dataclass
class ToolCall:
    """一次工具调用的治理描述——与 AETHER 的 agent.kernel.ToolCall 解耦。"""
    call_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    agent_id: str = ""
    tool_name: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    risk_level: RiskLevel = RiskLevel.SAFE
    timestamp: float = field(default_factory=time.time)
    context: dict[str, Any] = field(default_factory=dict)
@dataclass
class GovernanceResult:
    """治理引擎的判定结果。"""

    decision: Decision
    reason: str = ""
    matched_rule: str = ""
    audit_hash: str = ""
    requires_approval_from: str = ""

    def __repr__(self) -> str:  # P2-3
        return (
            f"GovernanceResult(decision={self.decision.value}, "
            f"reason={self.reason!r}, rule={self.matched_rule!r})"
        )


@dataclass
class AgentIdentity:
    """Agent 身份标识——治理内核看到的 Agent 视图。"""

    agent_id: str
    display_name: str = ""
    trust_score: float = 0.5
    ring: ExecutionRing = ExecutionRing.RING_3_SANDBOX
    capabilities: list[str] = field(default_factory=list)
    bond_amount: float = 0.0
    # 信任动态调整（P2-1）
    violation_count: int = 0
    success_count: int = 0
    # 执行环切换审计（P3-3）
    last_ring: ExecutionRing | None = None
    ring_change_count: int = 0

    def assign_ring(self) -> ExecutionRing:
        if self.trust_score >= 0.95:
            new_ring = ExecutionRing.RING_0_PRIVILEGED
        elif self.trust_score >= 0.80:
            new_ring = ExecutionRing.RING_1_TRUSTED
        elif self.trust_score >= 0.50:
            new_ring = ExecutionRing.RING_2_STANDARD
        else:
            new_ring = ExecutionRing.RING_3_SANDBOX
        if new_ring != self.ring:
            self.last_ring = self.ring
            self.ring = new_ring
            self.ring_change_count += 1
        return self.ring

    def adjust_trust(self, delta: float) -> None:
        """动态调整信任分数，并重新分配执行环。"""
        self.trust_score = max(0.0, min(1.0, self.trust_score + delta))
        self.assign_ring()

    def record_violation(self) -> None:
        self.violation_count += 1
        self.adjust_trust(-0.05)

    def record_success(self) -> None:
        self.success_count += 1
        if self.success_count % 10 == 0:
            self.adjust_trust(0.02)

    def __repr__(self) -> str:  # P2-3
        return (
            f"AgentIdentity(agent_id={self.agent_id!r}, "
            f"trust_score={self.trust_score:.2f}, ring={self.ring.value}, "
            f"violations={self.violation_count}, successes={self.success_count})"
        )
class GovernanceHook(Protocol):
    """治理钩子协议——AETHER 内核通过这个协议调用治理能力。    这是双内核之间的唯一接口。AETHER 内核只依赖此协议，    不依赖任何具体治理实现。治理内核实现此协议后即可挂载。    """
    def before_tool_call(        self, call: ToolCall, agent: AgentIdentity,    ) -> GovernanceResult:
        """工具调用前的治理检查。返回决策。"""
        ...
    def after_tool_call(        self, call: ToolCall, result: Any, agent: AgentIdentity,    ) -> None:
        """工具调用后的审计写入。"""
        ...
    def on_plugin_start(self, plugin_name: str) -> GovernanceResult:
        """插件启动前的治理检查。"""
        ...
    def on_kill_switch(self, reason: str, agents: list[str]) -> dict:
        """全局终止开关。"""
        ...