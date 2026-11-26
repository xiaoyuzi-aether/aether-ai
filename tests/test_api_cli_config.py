"""API / CLI / config / 策略引擎剩余分支 覆盖率测试。

配合 P1-2（覆盖率 ≥70%）：补足入口层（api.py / cli.py / config.py）
与 PolicyEngine 未覆盖的条件分支（hold_for_review / allow / in / lt /
equals / 空文件 / 风险分级兜底）。
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ether_ai.config import build_llm_backend, load_config
from ether_ai.governance.contracts import (
    AgentIdentity,
    Decision,
    ExecutionRing,
    RiskLevel,
    ToolCall,
)
from ether_ai.governance.policy_engine import PolicyEngine


def _policy(tmp_path: Path, rules: list[dict]) -> str:
    p = tmp_path / "p.yaml"
    p.write_text(yaml.dump({"rules": rules}, allow_unicode=True), encoding="utf-8")
    return str(p)


# ═══════════════ config ═══════════════
class TestConfig:
    def test_load_config_fallback(self, tmp_path, monkeypatch):
        import ether_ai.config as cfg_mod
        monkeypatch.setattr(cfg_mod, "DEFAULT_CONFIG_PATHS", [tmp_path / "nope.yaml"])
        cfg = cfg_mod.load_config()
        assert cfg["backend"] == "echo"

    def test_load_config_from_file(self, tmp_path):
        p = tmp_path / "llm.yaml"
        p.write_text(yaml.dump({"llm": {"backend": "echo", "temperature": 0.3}}),
                     encoding="utf-8")
        cfg = load_config(p)
        assert cfg["backend"] == "echo"
        assert cfg["temperature"] == 0.3

    def test_build_echo(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        b = build_llm_backend({"backend": "echo"})
        assert b.__class__.__name__ == "EchoBackend"

    def test_build_openai_fallback(self, tmp_path, monkeypatch):
        """openai 后端不可用（无服务）→ 自动回退 echo。"""
        monkeypatch.chdir(tmp_path)
        b = build_llm_backend({"backend": "openai", "openai": {
            "base_url": "http://127.0.0.1:9/v1", "model": "x"}})
        assert b.__class__.__name__ == "EchoBackend"

    def test_build_unknown_raises(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        with pytest.raises(ValueError):
            build_llm_backend({"backend": "nope"})


# ═══════════════ PolicyEngine 剩余分支 ═══════════════
class TestPolicyEngineRemaining:
    def test_missing_policy_file(self, tmp_path):
        engine = PolicyEngine(tmp_path / "missing.yaml")
        assert engine.rules  # 仍有硬编码块
        assert any(r["id"].startswith("hardcoded_block_") for r in engine.rules)

    def test_hold_for_review_and_allow_effects(self, tmp_path):
        engine = PolicyEngine(_policy(tmp_path, [
            {"id": "h1", "tool": "a_tool", "effect": "hold_for_review", "reason": "审"},
            {"id": "h2", "tool": "b_tool", "effect": "allow", "reason": "放"},
        ]))
        agent = AgentIdentity(agent_id="a", trust_score=0.9)
        assert engine.evaluate(ToolCall(tool_name="a_tool"), agent).decision == Decision.HOLD_FOR_REVIEW
        assert engine.evaluate(ToolCall(tool_name="b_tool"), agent).decision == Decision.ALLOW

    def test_risk_fallback(self, tmp_path):
        engine = PolicyEngine(_policy(tmp_path, []))
        agent = AgentIdentity(agent_id="a", trust_score=0.9)
        # 无匹配 + CRITICAL → 需审批
        assert engine.evaluate(
            ToolCall(tool_name="x", risk_level=RiskLevel.CRITICAL), agent
        ).decision == Decision.REQUIRE_APPROVAL
        # 无匹配 + SENSITIVE + 沙箱 → deny
        sandbox = AgentIdentity(agent_id="s", trust_score=0.1)
        assert engine.evaluate(
            ToolCall(tool_name="x", risk_level=RiskLevel.SENSITIVE), sandbox
        ).decision == Decision.DENY

    def test_ring_mismatch_skips_rule(self, tmp_path):
        engine = PolicyEngine(_policy(tmp_path, [
            {"id": "only-r3", "tool": "sh", "effect": "deny", "ring": "ring_3"},
        ]))
        trusted = AgentIdentity(agent_id="a", trust_score=0.9,
                                ring=ExecutionRing.RING_1_TRUSTED)
        assert engine.evaluate(ToolCall(tool_name="sh"), trusted).decision == Decision.ALLOW

    def test_constraints_in_lt_equals_and_non_dict(self, tmp_path):
        engine = PolicyEngine(_policy(tmp_path, [
            {"id": "in-rule", "tool": "t1", "effect": "deny",
             "condition": {"mode": {"in": ["a", "b"]}}, "reason": "x"},
            {"id": "lt-rule", "tool": "t2", "effect": "deny",
             "condition": {"size": {"lt": 10}}, "reason": "x"},
            {"id": "eq-rule", "tool": "t3", "effect": "deny",
             "condition": {"name": {"equals": "admin"}}, "reason": "x"},
        ]))
        agent = AgentIdentity(agent_id="a", trust_score=0.9)
        assert engine.evaluate(ToolCall(tool_name="t1", params={"mode": "b"}), agent).decision == Decision.DENY
        assert engine.evaluate(ToolCall(tool_name="t2", params={"size": 5}), agent).decision == Decision.DENY
        assert engine.evaluate(ToolCall(tool_name="t3", params={"name": "admin"}), agent).decision == Decision.DENY
        # params 非 dict / 嵌套 key / actual None 均不命中
        assert engine.evaluate(ToolCall(tool_name="t1", params="str"), agent).decision == Decision.ALLOW
        assert engine.evaluate(ToolCall(tool_name="t1", params={"mode": "z"}), agent).decision == Decision.ALLOW
        assert engine.evaluate(ToolCall(tool_name="t1"), agent).decision == Decision.ALLOW


# ═══════════════ API（TestClient） ═══════════════
@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("SETTLEMENT_DB_PATH", str(tmp_path / "settlement.db"))
    monkeypatch.setenv("POLICY_PATH", str(tmp_path / "policy.yaml"))
    (tmp_path / "policy.yaml").write_text(
        yaml.dump({"rules": []}, allow_unicode=True), encoding="utf-8")
    import importlib

    import ether_ai.api as api_mod
    importlib.reload(api_mod)
    from fastapi.testclient import TestClient
    with TestClient(api_mod.app) as client:
        yield client, api_mod


class TestAPI:
    def test_health(self, api_client):
        client, _ = api_client
        assert client.get("/health").json()["status"] == "ok"

    def test_tools(self, api_client):
        client, _ = api_client
        resp = client.get("/tools")
        assert resp.status_code == 200
        assert isinstance(resp.json(), dict)

    def test_run(self, api_client, monkeypatch):
        client, api_mod = api_client
        calls = {}

        class FakeKernel:
            def __init__(self, max_steps=10):
                calls["max_steps"] = max_steps

            def run(self, task):
                return {"done": True, "task": task, "steps": []}

        monkeypatch.setattr(api_mod, "_build_kernel", FakeKernel)
        resp = client.post("/run", json={"task": "hi", "max_steps": 3})
        assert resp.status_code == 200
        assert resp.json()["done"] is True
        assert calls["max_steps"] == 3

    def test_pending_and_approve(self, api_client):
        client, api_mod = api_client
        # 未挂起 → 404
        assert client.post("/approve", json={"tool_call_id": "nope", "approved": True}).status_code == 404
        # 挂起后审批
        api_mod._pending_approvals["tc-1"] = False
        resp = client.post("/approve", json={"tool_call_id": "tc-1", "approved": True})
        assert resp.json() == {"approved": True}
        assert client.get("/pending-approvals").json()["pending"] == ["tc-1"]

    def test_memory_dump(self, api_client):
        client, _ = api_client
        resp = client.get("/memory")
        assert "stats" in resp.json()

    def test_governance_endpoints(self, api_client):
        client, _ = api_client
        assert client.get("/governance/audit/verify").json()["ok"] is True
        assert client.get("/governance/audit/recent").json()["recent"] == []
        assert "sessions" in client.get("/governance/stats").json()
        ks = client.post("/governance/kill-switch",
                         json={"reason": "test", "agents": ["a1"]})
        assert ks.json()["compensation_steps"] == 1
        assert client.get("/governance/settlements").json()["settlements"] == []
        assert client.get("/governance/balance/agent-1").json()["agent_id"] == "agent-1"

    def test_agents_register_list_delete(self, api_client):
        client, _ = api_client
        r = client.post("/governance/agents/register",
                        json={"agent_id": "a1", "display_name": "Alpha", "trust_score": 0.9})
        assert r.json()["ring"] == "ring_1"
        # 重复注册 → 409
        assert client.post("/governance/agents/register",
                           json={"agent_id": "a1"}).status_code == 409
        lst = client.get("/governance/agents").json()
        assert lst["agents"][0]["agent_id"] == "a1"
        assert client.delete("/governance/agents/a1").json() == {"unregistered": "a1"}
        assert client.delete("/governance/agents/a1").status_code == 404


# ═══════════════ CLI ═══════════════
@pytest.fixture()
def cli_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("SETTLEMENT_DB_PATH", str(tmp_path / "settlement.db"))
    monkeypatch.setenv("POLICY_PATH", str(tmp_path / "policy.yaml"))
    (tmp_path / "policy.yaml").write_text(
        yaml.dump({"rules": []}, allow_unicode=True), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    from click.testing import CliRunner

    from ether_ai.cli import main
    return CliRunner(), main


class TestCLI:
    def test_governance_verify_audit(self, cli_runner):
        runner, main = cli_runner
        r = runner.invoke(main, ["governance", "verify-audit"])
        assert r.exit_code == 0
        assert "✓" in r.output

    def test_governance_stats(self, cli_runner):
        runner, main = cli_runner
        r = runner.invoke(main, ["governance", "stats"])
        assert r.exit_code == 0
        assert "sessions" in r.output

    def test_governance_kill_switch_and_audit(self, cli_runner):
        runner, main = cli_runner
        r = runner.invoke(main, ["governance", "kill-switch", "--reason", "x", "--agents", "a1"])
        assert r.exit_code == 0
        r2 = runner.invoke(main, ["governance", "audit-recent", "--limit", "5"])
        assert r2.exit_code == 0
        assert "kill_switch" in r2.output

    def test_governance_balance(self, cli_runner):
        runner, main = cli_runner
        r = runner.invoke(main, ["governance", "balance", "agent-1"])
        assert r.exit_code == 0

    def test_plugin_search_empty(self, cli_runner):
        runner, main = cli_runner
        r = runner.invoke(main, ["plugin", "search"])
        assert r.exit_code == 0
