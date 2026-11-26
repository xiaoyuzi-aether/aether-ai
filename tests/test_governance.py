"""治理包单元测试（P1-3）— 覆盖审计链、策略引擎、KillSwitch、结算账本、
会话隔离、A2A 协调、专家规则、能耗调度、治理中间件与信任动态调整。

安全关键组件的确定性验证：审计链篡改检测、HMAC 防伪造、策略命中、
终止开关补偿、执行环切换审计。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml

from ether_ai.governance import GovernanceMiddleware
from ether_ai.governance.a2a_coordinator import A2ACoordinator, A2AMessage, A2AResponse
from ether_ai.governance.audit_chain import AuditChain
from ether_ai.governance.contracts import (
    AgentIdentity,
    Decision,
    ExecutionRing,
    GovernanceResult,
    ToolCall,
)
from ether_ai.governance.energy_scheduler import (
    EnergyAwareScheduler,
    Priority,
    ScheduledTask,
)
from ether_ai.governance.expert_rules import ExpertRuleEngine, seed_industrial_example
from ether_ai.governance.kill_switch import KillSwitch
from ether_ai.governance.policy_engine import PolicyEngine
from ether_ai.governance.session_manager import SessionManager
from ether_ai.governance.settlement_ledger import SettlementLedger


# ═══════════════ 策略引擎 ═══════════════
def _write_policy(tmp_path: Path, rules: list[dict]) -> str:
    p = tmp_path / "policy.yaml"
    p.write_text(yaml.dump({"rules": rules}, allow_unicode=True), encoding="utf-8")
    return str(p)


TEST_RULES = [
    {
        "id": "block-system-write",
        "tool": "file_write",
        "effect": "deny",
        "condition": {"path": {"startsWith": "/etc/"}},
        "reason": "禁止写入系统目录",
    },
    {
        "id": "data-export-approval",
        "tool": "data_export",
        "effect": "require_approval",
        "approver": "data_officer",
        "reason": "数据导出需审批",
    },
]


class TestPolicyEngine:
    def test_deny_system_write(self, tmp_path):
        engine = PolicyEngine(_write_policy(tmp_path, TEST_RULES))
        call = ToolCall(tool_name="file_write", params={"path": "/etc/passwd"})
        agent = AgentIdentity(agent_id="test", trust_score=0.85)
        result = engine.evaluate(call, agent)
        assert result.decision == Decision.DENY
        assert result.matched_rule == "block-system-write"

    def test_allow_normal_write(self, tmp_path):
        engine = PolicyEngine(_write_policy(tmp_path, TEST_RULES))
        call = ToolCall(tool_name="file_write", params={"path": "/tmp/x.txt"})
        agent = AgentIdentity(agent_id="test", trust_score=0.85)
        result = engine.evaluate(call, agent)
        assert result.decision == Decision.ALLOW

    def test_require_approval_export(self, tmp_path):
        engine = PolicyEngine(_write_policy(tmp_path, TEST_RULES))
        call = ToolCall(tool_name="data_export")
        agent = AgentIdentity(agent_id="test", trust_score=0.85)
        result = engine.evaluate(call, agent)
        assert result.decision == Decision.REQUIRE_APPROVAL
        assert result.requires_approval_from == "data_officer"

    def test_hardcoded_blocks(self, tmp_path):
        """方案 A：PolicyDSL 硬编码封锁已迁移至 PolicyEngine.HARDCODED_BLOCKS。"""
        engine = PolicyEngine(_write_policy(tmp_path, []))
        for tool in ("self_replicate", "transfer_money", "control_weapon"):
            call = ToolCall(tool_name=tool)
            agent = AgentIdentity(agent_id="a", trust_score=0.99)
            result = engine.evaluate(call, agent)
            assert result.decision == Decision.DENY
            assert "hardcoded_block" in result.matched_rule

    def test_ring_deny(self, tmp_path):
        rules = [
            {
                "id": "sandbox-no-exec",
                "tool": "shell_exec",
                "effect": "deny",
                "ring": "ring_3",
                "reason": "沙箱禁止执行",
            }
        ]
        engine = PolicyEngine(_write_policy(tmp_path, rules))
        agent = AgentIdentity(agent_id="a", trust_score=0.2)  # ring_3
        agent.assign_ring()
        result = engine.evaluate(ToolCall(tool_name="shell_exec"), agent)
        assert result.decision == Decision.DENY

    def test_condition_gt(self, tmp_path):
        rules = [
            {
                "id": "high-payment",
                "tool": "make_payment",
                "effect": "require_approval",
                "condition": {"amount": {"gt": 100}},
                "reason": "大额支付需审批",
            }
        ]
        engine = PolicyEngine(_write_policy(tmp_path, rules))
        agent = AgentIdentity(agent_id="a", trust_score=0.9)
        assert engine.evaluate(
            ToolCall(tool_name="make_payment", params={"amount": 500}), agent
        ).decision == Decision.REQUIRE_APPROVAL
        assert engine.evaluate(
            ToolCall(tool_name="make_payment", params={"amount": 50}), agent
        ).decision == Decision.ALLOW


# ═══════════════ 审计链 ═══════════════
class TestAuditChain:
    def test_append_and_verify(self, tmp_path):
        chain = AuditChain(tmp_path / "audit.db", buffer_size=1)
        h1 = chain.append({"type": "test", "action": "allow"})
        h2 = chain.append({"type": "test", "action": "deny"})
        assert h1 != h2
        ok, msg = chain.verify_chain()
        assert ok, msg

    def test_tamper_detection(self, tmp_path):
        chain = AuditChain(tmp_path / "audit.db", buffer_size=1)
        chain.append({"type": "test", "action": "allow"})
        chain.append({"type": "test", "action": "deny"})
        # 直接篡改数据库
        with sqlite3.connect(chain.db_path) as conn:
            conn.execute(
                "UPDATE audit_log SET payload = '{\"tampered\": true}' WHERE seq = 1"
            )
        ok, msg = chain.verify_chain()
        assert not ok

    def test_hmac_detects_forgery_with_wrong_key(self, tmp_path):
        """用密钥 A 写入的链，换密钥 B 验证必须失败（防伪造）。"""
        chain_a = AuditChain(tmp_path / "a.db", secret_key="key-a", buffer_size=1)
        chain_a.append({"type": "test", "action": "allow"})
        chain_b = AuditChain(tmp_path / "a.db", secret_key="key-b")
        ok, msg = chain_b.verify_chain()
        assert not ok, "不同密钥下验证应失败"

    def test_buffer_batch_write(self, tmp_path):
        chain = AuditChain(tmp_path / "audit.db", buffer_size=3)
        chain.append({"type": "t", "n": 1})
        chain.append({"type": "t", "n": 2})
        assert len(chain._buffer) == 2  # 未满 3 条，仍在缓冲
        chain.append({"type": "t", "n": 3})  # 满 3 条触发批量写入
        assert len(chain._buffer) == 0
        assert chain.count() == 3
        ok, _ = chain.verify_chain()
        assert ok

    def test_wal_mode_enabled(self, tmp_path):
        chain = AuditChain(tmp_path / "audit.db")
        with sqlite3.connect(chain.db_path) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode == "wal"


# ═══════════════ 终止开关 ═══════════════
class TestKillSwitch:
    def test_terminate_and_check(self):
        ks = KillSwitch()
        report = ks.activate("test", ["agent-1"])
        assert ks.is_terminated("agent-1")
        assert not ks.is_terminated("agent-2")
        assert report["compensation_steps"] == 1

    def test_reset(self):
        ks = KillSwitch()
        ks.activate("r", ["a"])
        ks.reset()
        assert not ks.is_active
        assert not ks.is_terminated("a")


# ═══════════════ 结算账本 ═══════════════
class TestSettlementLedger:
    def test_record_and_balance(self, tmp_path):
        ledger = SettlementLedger(tmp_path / "settlement.db")
        ref = ledger.record("alice", "bob", 5.0, memo="help")
        assert ref.startswith("tx-")
        bal = ledger.balance("alice")
        assert bal["paid"] == 5.0
        assert ledger.balance("bob")["received"] == 5.0
        assert len(ledger.history(10)) == 1

    def test_wal_mode_enabled(self, tmp_path):
        ledger = SettlementLedger(tmp_path / "settlement.db")
        with sqlite3.connect(ledger.db_path) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode == "wal"


# ═══════════════ 会话 / A2A / 专家 / 能耗 ═══════════════
class TestSessionManager:
    def test_quota_enforced(self):
        sm = SessionManager()
        agent = AgentIdentity(agent_id="a", trust_score=0.8)
        s = sm.create(agent)
        assert s.active
        assert s.agent.ring == ExecutionRing.RING_1_TRUSTED  # 0.8 → ring_1
        assert sm.record_call(s.session_id, cost=0.01)
        sm.terminate(s.session_id)
        assert not sm.record_call(s.session_id)


class TestA2ACoordinator:
    def test_send_respond_settles(self, tmp_path):
        ledger = SettlementLedger(tmp_path / "s.db")
        a2a = A2ACoordinator(ledger)
        msg = A2AMessage(sender_id="alice", receiver_id="bob", intent="help")
        a2a.send(msg)
        ref = a2a.respond(msg, A2AResponse(responder_id="bob", settlement_amount=2.0))
        assert ref.startswith("tx-")
        assert ledger.balance("alice")["received"] == 2.0
        conv = a2a.get_conversation("alice")
        assert any(c["response_status"] == "ok" for c in conv)


class TestExpertRuleEngine:
    def test_seed_and_diagnose(self):
        engine = ExpertRuleEngine()
        path_id = seed_industrial_example(engine)
        assert path_id == "vibration-thermal"
        hits = engine.diagnose({"vibration_hz": 50, "temperature_c": 90, "duration_min": 60})
        assert len(hits) == 2
        assert hits[0]["confidence"] >= 0.85


class TestEnergyScheduler:
    def test_deferrable_queued_at_peak(self):
        sched = EnergyAwareScheduler(price_threshold_high=0.0)  # 强制高峰
        task = ScheduledTask(task_id="t1", tool_name="x", priority=Priority.DEFERRABLE, estimated_cost_usd=0.1)
        out = sched.schedule(task)
        assert out["action"] == "queued"
        assert sched.stats()["queued"] == 1


# ═══════════════ 治理中间件 + 信任动态调整 ═══════════════
class TestGovernanceMiddleware:
    def test_before_tool_call_deny_and_audit(self, tmp_path):
        gov = GovernanceMiddleware(
            policy_path=_write_policy(tmp_path, TEST_RULES),
            audit_db=str(tmp_path / "audit.db"),
            settlement_db=str(tmp_path / "settlement.db"),
        )
        agent = AgentIdentity(agent_id="aether-agent", trust_score=0.85)
        call = ToolCall(tool_name="file_write", params={"path": "/etc/passwd"})
        result = gov.before_tool_call(call, agent)
        assert result.decision == Decision.DENY
        assert result.audit_hash  # 已写审计链
        ok, _ = gov.verify_audit()
        assert ok

    def test_trust_adjustment_on_violation(self):
        """P2-1：违规降低信任、环降级；成功后按 10 次节奏提升。"""
        agent = AgentIdentity(agent_id="a", trust_score=0.85)
        agent.assign_ring()
        assert agent.ring == ExecutionRing.RING_1_TRUSTED
        agent.record_violation()  # -0.05
        assert agent.trust_score == pytest.approx(0.80)
        # 连续违规 → 跌破 0.80 → 降级到 ring_2
        agent.record_violation()
        assert agent.ring == ExecutionRing.RING_2_STANDARD
        # 成功 10 次 → +0.02
        for _ in range(10):
            agent.record_success()
        assert agent.trust_score == pytest.approx(0.77)
        assert agent.violation_count == 2
        assert agent.success_count == 10

    def test_ring_change_audited(self, tmp_path):
        """P3-3：执行环切换写入审计链。"""
        gov = GovernanceMiddleware(
            policy_path=_write_policy(tmp_path, []),
            audit_db=str(tmp_path / "audit.db"),
            settlement_db=str(tmp_path / "settlement.db"),
        )
        agent = AgentIdentity(agent_id="a", trust_score=0.85)
        agent.assign_ring()  # ring_1
        gov.before_tool_call(ToolCall(tool_name="calculator"), agent)
        agent.record_violation()  # 触发环切换 ring_1 → ring_2
        gov.before_tool_call(ToolCall(tool_name="calculator"), agent)
        kinds = [
            r["payload"].get("type")
            for r in gov.audit.get_recent(50)
        ]
        assert "ring_change" in kinds

    def test_repr_readable(self):
        """P2-3：核心数据类 __repr__ 可读。"""
        r = GovernanceResult(decision=Decision.DENY, reason="x", matched_rule="r1")
        assert "GovernanceResult" in repr(r) and "deny" in repr(r)
        a = AgentIdentity(agent_id="a", trust_score=0.9)
        assert "AgentIdentity" in repr(a)
