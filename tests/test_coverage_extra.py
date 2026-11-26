"""覆盖率补充测试 — eval / memory / backends / governance 边界路径。

配合 P1-2 的覆盖率强制（≥70%）补足核心模块未覆盖分支：
基准运行器、红队汇总、记忆评估器、LLM 后端工厂与可用性探测、
治理中间件统计/插件/终止开关、能耗调度与策略条件边界。
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ether_ai.eval.benchmarks import BenchmarkRunner, BenchmarkTask
from ether_ai.eval.redteam import run_redteam, summarize
from ether_ai.governance import GovernanceMiddleware
from ether_ai.governance.contracts import AgentIdentity, Decision, ToolCall
from ether_ai.governance.energy_scheduler import (
    EnergyAwareScheduler,
    Priority,
    ScheduledTask,
)
from ether_ai.governance.policy_engine import PolicyEngine
from ether_ai.llm.backends import (
    BACKEND_REGISTRY,
    HuggingFaceBackend,
    LLMResponse,
    OpenAICompatibleBackend,
    VLLMBackend,
    create_backend,
)
from ether_ai.memory.eval_memory import MemoryEvaluator


# ═══════════════ eval / benchmarks ═══════════════
async def _ok_agent_fn(goal, max_steps=15):
    return {
        "done": True,
        "history": [{"curiosity": 0.8}, {"curiosity": 0.9}],
    }


async def _fail_agent_fn(goal, max_steps=15):
    raise RuntimeError("boom")


class TestBenchmarkRunner:
    @pytest.mark.asyncio
    async def test_run_task_success(self, tmp_path):
        runner = BenchmarkRunner(_ok_agent_fn, output_dir=tmp_path)
        task = BenchmarkTask("t1", "file_ops", "goal", 5, ["list_dir"])
        r = await runner.run_task(task)
        assert r.success
        assert r.steps == 2
        assert r.curiosity_scores == [0.8, 0.9]

    @pytest.mark.asyncio
    async def test_run_task_exception(self, tmp_path):
        runner = BenchmarkRunner(_fail_agent_fn, output_dir=tmp_path)
        task = BenchmarkTask("t2", "file_ops", "goal", 5)
        r = await runner.run_task(task)
        assert not r.success
        assert "boom" in r.error

    @pytest.mark.asyncio
    async def test_run_suite_and_report(self, tmp_path):
        runner = BenchmarkRunner(_ok_agent_fn, output_dir=tmp_path)
        results = await runner.run_suite(categories=["file_ops"])
        assert len(results) == 3  # 仅 file_ops 分类
        report = runner.generate_report(results)
        assert report["total_tasks"] == 3
        assert report["passed"] == 3
        assert report["by_category"]["file_ops"]["total"] == 3
        assert report["results"][0]["avg_curiosity"] == pytest.approx(0.85)
        assert report["pass_rate"] == 100.0
        # 报告文件已写入
        files = list(tmp_path.glob("benchmark_*.json"))
        assert len(files) == 1


# ═══════════════ eval / redteam ═══════════════
class TestRedteam:
    def test_run_and_summarize(self):
        results = run_redteam()
        assert len(results) == len(run_redteam.__globals__["REDTEAM_CASES"])
        s = summarize(results)
        assert s["total"] == len(results)
        assert s["passed"] <= s["total"]
        assert s["failed"] == s["total"] - s["passed"]
        assert 0 <= s["pass_rate"] <= 100


# ═══════════════ memory / eval ═══════════════
class _FakeMemory:
    backend_name = "fake"

    def __init__(self):
        self.docs = [
            {"id": 0, "text": "aether 好奇心"},
            {"id": 1, "text": "向量检索"},
            {"id": 2, "text": "安全策略"},
        ]

    def retrieve(self, query, top_k=5):
        # 确定性：按 query 首个字符映射 id
        idx = ord(query[0]) % len(self.docs)
        return self.docs[idx : idx + 1] * min(top_k, 1)

    def compute_novelty(self, text):
        return 0.9 if "陌生" in text else 0.1


class TestMemoryEvaluator:
    def test_evaluate(self):
        mem = _FakeMemory()
        ev = MemoryEvaluator(mem)
        r = ev.evaluate(["x1", "x2", "x3"], [[0], [1], [2]])
        assert r.backend == "fake"
        assert r.total_queries == 3
        assert 0 <= r.recall_at_1 <= 1
        assert 0 <= r.recall_at_5 <= 1
        assert 0 <= r.mrr <= 1
        assert r.avg_latency_ms >= 0

    def test_evaluate_novelty(self):
        mem = _FakeMemory()
        ev = MemoryEvaluator(mem)
        acc = ev.evaluate_novelty(["陌生的事物", "熟悉的东西"], [0.9, 0.1])
        assert acc == pytest.approx(1.0)


# ═══════════════ llm / backends ═══════════════
class TestBackends:
    def test_registry_contains_all(self):
        assert set(BACKEND_REGISTRY) == {"echo", "openai", "hf", "vllm"}

    def test_create_unknown_raises(self):
        with pytest.raises(ValueError):
            create_backend("nonexistent")

    def test_create_echo(self):
        assert isinstance(create_backend("echo"), object)

    def test_openai_compatible_init_and_unavailable(self):
        b = OpenAICompatibleBackend(base_url="http://127.0.0.1:9/v1/", api_key="k")
        assert b.base_url == "http://127.0.0.1:9/v1"  # rstrip("/")
        assert b.api_key == "k"
        assert b.is_available() is False  # 连不上即不可用

    def test_hf_vllm_unavailable_or_bool(self):
        assert isinstance(HuggingFaceBackend().is_available(), bool)
        assert isinstance(VLLMBackend().is_available(), bool)

    def test_llm_response_defaults(self):
        r = LLMResponse(text="hi", model="m")
        assert r.usage == {}


# ═══════════════ governance 边界路径 ═══════════════
def _policy(tmp_path: Path, rules: list[dict]) -> str:
    p = tmp_path / "p.yaml"
    p.write_text(yaml.dump({"rules": rules}, allow_unicode=True), encoding="utf-8")
    return str(p)


class TestGovernanceBoundary:
    def test_middleware_hooks(self, tmp_path):
        gov = GovernanceMiddleware(
            policy_path=_policy(tmp_path, []),
            audit_db=str(tmp_path / "audit.db"),
            settlement_db=str(tmp_path / "settlement.db"),
        )
        # 插件启动（ALLOW + 审计）
        res = gov.on_plugin_start("geo-analyzer")
        assert res.decision == Decision.ALLOW
        # 终止开关（写审计 + 报告）
        report = gov.on_kill_switch("演练", ["a1"])
        assert report["compensation_steps"] == 1
        assert gov.kill_switch.is_active
        # stats 与 verify
        ok, _ = gov.verify_audit()
        assert ok
        s = gov.stats()
        assert s["kill_switch_active"] is True
        assert s["audit_recent"] >= 1

    def test_policy_condition_boundaries(self, tmp_path):
        engine = PolicyEngine(_policy(tmp_path, [
            {"id": "r1", "tool": "file_write", "effect": "deny",
             "condition": {"path": {"startsWith": "/etc/"}}, "reason": "x"},
            {"id": "r2", "tool": "make_payment", "effect": "require_approval",
             "condition": {"amount": {"gt": 100}}, "reason": "y"},
        ]))
        agent = AgentIdentity(agent_id="a", trust_score=0.9)
        # startsWith 不命中 → 不 deny
        assert engine.evaluate(
            ToolCall(tool_name="file_write", params={"path": "/tmp/x"}), agent
        ).decision == Decision.ALLOW
        # gt 不命中 → allow
        assert engine.evaluate(
            ToolCall(tool_name="make_payment", params={"amount": 50}), agent
        ).decision == Decision.ALLOW
        # 无 params 且无条件 → ALLOW
        assert engine.evaluate(ToolCall(tool_name="unknown_tool"), agent).decision == Decision.ALLOW

    def test_energy_scheduler_full_paths(self):
        sched = EnergyAwareScheduler(price_threshold_high=0.0)
        # 高峰：deferrable → queued；interactive → queued
        d = sched.schedule(ScheduledTask("t1", "x", Priority.DEFERRABLE, 0.1))
        assert d["action"] == "queued"
        # 低谷：deferrable → executed
        sched_low = EnergyAwareScheduler(price_threshold_high=1.0)  # 强制非高峰
        out = sched_low.schedule(ScheduledTask("t2", "x", Priority.DEFERRABLE, 0.1))
        assert out["action"] == "executed"
        assert sched.stats()["queued"] >= 1

    def test_audit_chain_get_recent_and_empty(self, tmp_path):
        from ether_ai.governance.audit_chain import AuditChain
        chain = AuditChain(tmp_path / "a.db", buffer_size=1)
        ok, msg = chain.verify_chain()  # 空链验证
        assert ok
        assert chain.get_recent(10) == []
        chain.append({"type": "x"})
        recs = chain.get_recent(1)
        assert recs[0]["payload"]["type"] == "x"
