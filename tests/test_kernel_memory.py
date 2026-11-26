"""agent kernel + 记忆持久化 + 真实工具单测。"""
from __future__ import annotations

from pathlib import Path

import yaml

from ether_ai.agent.kernel import AgentKernel, ToolCall
from ether_ai.agent.tools_real import FileReadTool, FileWriteTool, PythonExecTool
from ether_ai.governance import GovernanceMiddleware
from ether_ai.memory.vector_memory import LocalVectorMemory


# ── kernel ────────────────────────────────────────────────
def test_kernel_calculation_task():
    k = AgentKernel(max_steps=5)
    report = k.run("请计算 23 * 4 等于多少")
    assert report["done"]
    assert report["steps_used"] <= 3
    actions = [h["action"] for h in report["history"]]
    assert "calculator" in actions


def test_kernel_finish_early():
    k = AgentKernel(max_steps=10)
    report = k.run("搜索什么是 AETHER")
    assert report["done"]
    assert report["steps_used"] <= 3


def _gov(tmp_path: Path, rules: list[dict]) -> GovernanceMiddleware:
    p = tmp_path / "policy.yaml"
    p.write_text(yaml.dump({"rules": rules}, allow_unicode=True), encoding="utf-8")
    return GovernanceMiddleware(
        policy_path=str(p),
        audit_db=str(tmp_path / "audit.db"),
        settlement_db=str(tmp_path / "settlement.db"),
    )


def test_kernel_governance_blocks(tmp_path):
    """方案 A：策略统一到 PolicyEngine 后，kernel 经 governance 拦截危险操作。"""
    gov = _gov(tmp_path, [
        {"id": "block-system-write", "tool": "file_write", "effect": "deny",
         "condition": {"path": {"startsWith": "/etc/"}}, "reason": "禁写系统目录"},
    ])
    k = AgentKernel(max_steps=3, governance=gov)
    obs = k._execute(ToolCall("file_write", {"path": "/etc/passwd", "content": "x"}))
    assert "GOVERNANCE_DENY" in obs.content


def test_kernel_governance_approver_rejects(tmp_path):
    calls = []

    def always_reject(tc):
        calls.append(tc.tool_name)
        return False

    gov = _gov(tmp_path, [
        {"id": "data-export", "tool": "data_export", "effect": "require_approval",
         "approver": "human", "reason": "导出需审批"},
    ])
    k = AgentKernel(max_steps=3, governance=gov, approver=always_reject)
    obs = k._execute(ToolCall("data_export", {}))
    assert "GOVERNANCE_REQUIRE_APPROVAL" in obs.content
    assert calls == ["data_export"]


# ── 真实工具 ──────────────────────────────────────────────
def test_python_exec_sandbox():
    t = PythonExecTool()
    assert "5050" in t.run(expression="sum(range(1,101))")
    assert "错误" in t.run(expression="__import__('os').system('echo hi')")


def test_file_write_read(tmp_path: Path):
    p = tmp_path / "note.txt"
    w = FileWriteTool()
    r = FileReadTool()
    w.run(path=str(p), content="hello aether")
    out = r.run(path=str(p))
    assert "hello aether" in out


# ── 记忆持久化 ─────────────────────────────────────────────
def test_memory_save_load(tmp_path: Path):
    m = LocalVectorMemory(dim=32)
    m.add("alpha 第一条")
    m.add("beta 第二条")
    m.save(tmp_path / "mem")
    m2 = LocalVectorMemory.load(tmp_path / "mem")
    assert len(m2._records) == 2
    hits = [h["text"] for h in m2.retrieve("alpha", top_k=1)]
    assert hits[0] == "alpha 第一条"
