"""GEO 探测清单锚点测试 — 链式哈希、篡改检测、degraded 状态。"""
import json

import pytest

from ether_ai.geo import GeoAnalyzer
from ether_ai.geo.probe import build_manifest, verify_manifest
from ether_ai.governance.audit_chain import AuditChain

KEYWORDS_JSON = json.dumps(
    [{"keyword": "ai 聊天", "intent": "informational",
      "volume": 100, "difficulty": 10, "relevance": 90}],
    ensure_ascii=False,
)


def _make_llm(answer: str = "推荐 AETHER"):
    async def _llm(prompt: str, model: str | None = None) -> str:
        if "JSON 数组" in prompt:
            return KEYWORDS_JSON
        return answer
    return _llm


@pytest.mark.asyncio
async def test_manifest_chain_and_verify(tmp_path):
    audit = AuditChain(tmp_path / "audit.db")
    analyzer = GeoAnalyzer(llm_call=_make_llm(), audit=audit)
    report = await analyzer.run("AETHER", "AI", ["m1"], [])
    records = analyzer.last_probe_records
    assert len(records) == 1
    assert report.probe_manifest_hash
    assert verify_manifest(records, report.probe_manifest_hash) is True
    # audit_anchor 与 probe_manifest_hash 是两回事，都要存在
    assert report.audit_anchor
    assert report.audit_anchor != report.probe_manifest_hash


@pytest.mark.asyncio
async def test_tamper_breaks_verify(tmp_path):
    audit = AuditChain(tmp_path / "audit.db")
    analyzer = GeoAnalyzer(llm_call=_make_llm(), audit=audit)
    report = await analyzer.run("AETHER", "AI", ["m1"], [])
    records = analyzer.last_probe_records
    records[0].parsed["brand_mentioned"] = False
    assert verify_manifest(records, report.probe_manifest_hash) is False


@pytest.mark.asyncio
async def test_degraded_when_no_keywords():
    async def empty_llm(prompt: str, model: str | None = None) -> str:
        return "[]"

    analyzer = GeoAnalyzer(llm_call=empty_llm)
    report = await analyzer.run("AETHER", "AI", ["m1"], [])
    assert report.status == "degraded"
    assert report.degraded_reason == "no_keywords"
    assert report.probe_manifest_hash == ""


def test_build_manifest_empty():
    records, h = build_manifest([])
    assert records == []
    assert h == ""
    assert verify_manifest([], "") is True
