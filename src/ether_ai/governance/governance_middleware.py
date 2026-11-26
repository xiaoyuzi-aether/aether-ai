"""治理中间件 — 实现 GovernanceHook，整合所有治理模块。"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from ether_ai.governance.a2a_coordinator import A2ACoordinator
from ether_ai.governance.audit_chain import AuditChain
from ether_ai.governance.contracts import (
    AgentIdentity,
    Decision,
    GovernanceResult,
    ToolCall,
)
from ether_ai.governance.energy_scheduler import EnergyAwareScheduler
from ether_ai.governance.expert_rules import ExpertRuleEngine
from ether_ai.governance.kill_switch import KillSwitch
from ether_ai.governance.policy_engine import PolicyEngine
from ether_ai.governance.session_manager import SessionManager
from ether_ai.governance.settlement_ledger import SettlementLedger

logger = logging.getLogger(__name__)


class GovernanceMiddleware:
    def __init__(
        self,
        policy_path: str | Path | None = None,
        audit_db: str | Path | None = None,
        settlement_db: str | Path | None = None,
    ):
        audit_db = str(audit_db or os.getenv("AUDIT_DB_PATH", "data/audit.db"))
        settlement_db = str(
            settlement_db or os.getenv("SETTLEMENT_DB_PATH", "data/settlement.db")
        )
        policy_path = str(
            policy_path or os.getenv("POLICY_PATH", "configs/policies.yaml")
        )
        Path(audit_db).parent.mkdir(parents=True, exist_ok=True)
        Path(settlement_db).parent.mkdir(parents=True, exist_ok=True)

        self.policy = PolicyEngine(policy_path)
        self.audit = AuditChain(audit_db)
        self.kill_switch = KillSwitch()
        self.sessions = SessionManager()
        self.settlement = SettlementLedger(settlement_db)
        self.a2a = A2ACoordinator(self.settlement)
        self.ontology = ExpertRuleEngine()
        self.energy = EnergyAwareScheduler()
        self._ring_audited: dict[str, int] = {}

    def before_tool_call(self, call: ToolCall, agent: AgentIdentity) -> GovernanceResult:
        if agent.ring_change_count > self._ring_audited.get(agent.agent_id, 0):
            self._ring_audited[agent.agent_id] = agent.ring_change_count
            self.audit.append({
                "type": "ring_change",
                "agent_id": agent.agent_id,
                "old_ring": agent.last_ring.value if agent.last_ring else None,
                "new_ring": agent.ring.value,
                "trust_score": round(agent.trust_score, 4),
            })

        if self.kill_switch.is_terminated(agent.agent_id):
            result = GovernanceResult(
                decision=Decision.DENY,
                reason="Agent 已被终止开关终止",
            )
            self._audit(call, agent, result)
            agent.record_violation()
            return result

        result = self.policy.evaluate(call, agent)
        self._audit(call, agent, result)
        if result.decision == Decision.DENY:
            agent.record_violation()
        return result

    def after_tool_call(self, call: ToolCall, result: Any, agent: AgentIdentity) -> None:
        self.audit.append({
            "type": "tool_result",
            "call_id": call.call_id,
            "agent_id": agent.agent_id,
            "tool": call.tool_name,
            "result_preview": str(result)[:200],
        })
        agent.record_success()

    def on_plugin_start(self, plugin_name: str) -> GovernanceResult:
        result = GovernanceResult(
            decision=Decision.ALLOW,
            reason=f"插件 {plugin_name} 允许启动",
        )
        self.audit.append({
            "type": "plugin_start",
            "plugin": plugin_name,
            "decision": result.decision.value,
        })
        return result

    def on_kill_switch(self, reason: str, agents: list[str]) -> dict:
        report = self.kill_switch.activate(reason, agents)
        self.audit.append({
            "type": "kill_switch",
            "reason": reason,
            "agents": agents,
            "report": report,
        })
        return report

    def _audit(self, call: ToolCall, agent: AgentIdentity,
               result: GovernanceResult) -> None:
        result.audit_hash = self.audit.append({
            "type": "governance_decision",
            "call_id": call.call_id,
            "agent_id": agent.agent_id,
            "tool": call.tool_name,
            "params": call.params,
            "decision": result.decision.value,
            "reason": result.reason,
        })

    def verify_audit(self) -> tuple[bool, str]:
        return self.audit.verify_chain()

    def stats(self) -> dict:
        recent = self.audit.get_recent(1000)
        return {
            "sessions": self.sessions.stats(),
            "kill_switch_active": self.kill_switch.is_active,
            "audit_recent": len(self.audit.get_recent(1)),
            "settlement": {"total_entries": len(self.settlement.history(1000))},
            "energy": self.energy.stats(),
            "retrieval": {
                "fetches": sum(1 for r in recent
                               if r["payload"].get("type") == "retrieval_fetch"),
                "pipelines": sum(1 for r in recent
                                 if r["payload"].get("type") == "retrieval_pipeline"),
            },
            "geo": {
                "reports": sum(1 for r in recent
                               if r["payload"].get("type") == "geo_report"),
            },
        }
