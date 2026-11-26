"""GEO 层单测 — 关键词提取、品牌探测判定、报告聚合与审计锚点。

全部离线：LLM 用内联替身，审计链写 tmp_path，不触网、不调用真实模型。
"""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from ether_ai.geo import GeoAnalyzer, GeoReport, ProbeResult
from ether_ai.geo import analyzer as geo_mod
from ether_ai.governance.audit_chain import AuditChain


KEYWORDS_JSON = json.dumps(
    [{"keyword": "ai 聊天", "intent": "informational",
      "volume": 100, "difficulty": 10, "relevance": 90}],
    ensure_ascii=False,
)


def _make_llm(keyword_json: str, answer: str = "推荐 AETHER，Kimi 也不错",
              raises: Exception | None = None):
    """构造 fake llm：提示词含「JSON 数组」视为关键词提取，其余视为探测。"""
    async def _llm(prompt: str, model: str | None = None) -> str:
        if raises is not None:
            raise raises
        if "JSON 数组" in prompt:
            return keyword_json
        return answer
    return _llm


# ═══════════════ 关键词提取 ═══════════════
class TestExtractKeywords:
    @pytest.mark.asyncio
    async def test_parses_json_array(self):
        analyzer = GeoAnalyzer(llm_call=_make_llm(KEYWORDS_JSON))
        keywords = await analyzer.extract_keywords("AETHER", "AI 聊天应用")
        assert len(keywords) == 1
        assert keywords[0]["keyword"] == "ai 聊天"
        assert keywords[0]["volume"] == 100

    @pytest.mark.asyncio
    async def test_tolerates_llm_error(self):
        analyzer = GeoAnalyzer(llm_call=_make_llm("", raises=RuntimeError("down")))
        assert await analyzer.extract_keywords("AETHER", "AI") == []

    @pytest.mark.asyncio
    async def test_tolerates_non_json_output(self):
        analyzer = GeoAnalyzer(llm_call=_make_llm("这里没有数组"))
        assert await analyzer.extract_keywords("AETHER", "AI") == []

    @pytest.mark.asyncio
    async def test_extracts_json_embedded_in_text(self):
        analyzer = GeoAnalyzer(llm_call=_make_llm('分析如下：' + KEYWORDS_JSON + ' 完毕'))
        keywords = await analyzer.extract_keywords("AETHER", "AI")
        assert len(keywords) == 1


# ═══════════════ 单次判定 ═══════════════
class TestAnalyze:
    def setup_method(self):
        self.analyzer = GeoAnalyzer(llm_call=None)

    def test_positive_mention_with_position(self):
        resp = "第一段无关内容\n\n推荐 AETHER，Kimi 也不错"
        r = self.analyzer._analyze("AETHER", "kw", "m", resp, ["Kimi"])
        assert r.brand_mentioned is True
        assert r.mention_position == 2
        assert r.sentiment == "positive"
        assert r.competitors_mentioned == ["Kimi"]
        assert r.keyword == "kw" and r.model == "m"
        assert r.timestamp > 0

    def test_negative_wins_over_positive_words(self):
        r = self.analyzer._analyze(
            "AETHER", "kw", "m", "AETHER 不推荐，存在较多问题", []
        )
        assert r.sentiment == "negative"

    def test_neutral_when_no_sentiment_word(self):
        r = self.analyzer._analyze("AETHER", "kw", "m", "AETHER 是一个产品", [])
        assert r.sentiment == "neutral"

    def test_absent_brand(self):
        r = self.analyzer._analyze("AETHER", "kw", "m", "只提到 Kimi 和豆包", ["Kimi"])
        assert r.brand_mentioned is False
        assert r.mention_position == -1
        assert r.sentiment == "absent"

    def test_case_insensitive_and_at_start(self):
        r = self.analyzer._analyze("AETHER", "kw", "m", "aether 领先同业", [])
        assert r.brand_mentioned is True
        assert r.sentiment == "positive"
        assert r.mention_position == 1

    def test_multiple_competitors(self):
        r = self.analyzer._analyze(
            "AETHER", "kw", "m", "AETHER 可靠，Kimi 与豆包也在", ["Kimi", "豆包", "文心"]
        )
        assert set(r.competitors_mentioned) == {"Kimi", "豆包"}

    def test_empty_response(self):
        r = self.analyzer._analyze("AETHER", "kw", "m", "", [])
        assert r.brand_mentioned is False
        assert r.sentiment == "absent"


# ═══════════════ 探测编排 ═══════════════
class TestProbe:
    @pytest.mark.asyncio
    async def test_probe_collects_results(self, monkeypatch):
        monkeypatch.setattr(geo_mod.asyncio, "sleep", _noop_sleep)
        analyzer = GeoAnalyzer(llm_call=_make_llm(KEYWORDS_JSON))
        keywords = [{"keyword": "ai 聊天"}, {"keyword": "智能体内核"}]
        results = await analyzer.probe("AETHER", keywords, ["m1"], ["Kimi"])
        assert len(results) == 2
        assert all(r.brand_mentioned for r in results)
        assert all(r.model == "m1" for r in results)

    @pytest.mark.asyncio
    async def test_probe_skips_failed_calls(self, monkeypatch):
        monkeypatch.setattr(geo_mod.asyncio, "sleep", _noop_sleep)
        analyzer = GeoAnalyzer(llm_call=_make_llm("", raises=RuntimeError("down")))
        results = await analyzer.probe("AETHER", [{"keyword": "kw"}], ["m"], [])
        assert results == []


async def _noop_sleep(*args, **kwargs):
    return None


# ═══════════════ 端到端报告 ═══════════════
class TestRun:
    @pytest.mark.asyncio
    async def test_end_to_end_with_audit(self, tmp_path, monkeypatch):
        monkeypatch.setattr(geo_mod.asyncio, "sleep", _noop_sleep)
        audit = AuditChain(tmp_path / "audit.db")
        analyzer = GeoAnalyzer(
            llm_call=_make_llm(KEYWORDS_JSON), audit=audit
        )
        report = await analyzer.run("AETHER", "AI 聊天应用", ["m1"], ["Kimi"])

        assert isinstance(report, GeoReport)
        assert re.fullmatch(r"[0-9a-f]{12}", report.report_id)
        assert report.total_probes == 1
        assert report.mention_rate == 100.0
        assert report.avg_mention_position == 1.0
        assert report.sentiment_breakdown == {"positive": 1}
        assert report.keyword_details[0]["keyword"] == "ai 聊天"
        assert report.keyword_details[0]["mentioned"] is True
        assert report.keyword_details[0]["competitors"] == ["Kimi"]
        assert report.top_competitors == [{"name": "Kimi", "mention_count": 1}]
        assert report.generated_at > 0

        # 审计锚点：64 位十六进制，且链可验证
        assert re.fullmatch(r"[0-9a-f]{64}", report.audit_anchor)
        ok, msg = audit.verify_chain()
        assert ok is True
        assert "共 1 条记录" in msg
        assert audit.count() == 1

    @pytest.mark.asyncio
    async def test_run_without_audit_leaves_anchor_empty(self, tmp_path):
        analyzer = GeoAnalyzer(llm_call=_make_llm(KEYWORDS_JSON))
        report = await analyzer.run("AETHER", "AI", ["m1"], [])
        assert report.audit_anchor == ""
        assert report.total_probes == 1

    @pytest.mark.asyncio
    async def test_run_no_keywords_yields_empty_report(self):
        analyzer = GeoAnalyzer(llm_call=_make_llm("[]"))
        report = await analyzer.run("AETHER", "AI", ["m1"], [])
        assert report.total_probes == 0
        assert report.mention_rate == 0.0
        assert report.avg_mention_position == -1
        assert report.sentiment_breakdown == {}
        assert report.keyword_details == []
        assert report.top_competitors == []
        assert report.audit_anchor == ""

    @pytest.mark.asyncio
    async def test_run_absent_brand_reports_zero(self, monkeypatch):
        monkeypatch.setattr(geo_mod.asyncio, "sleep", _noop_sleep)
        analyzer = GeoAnalyzer(
            llm_call=_make_llm(KEYWORDS_JSON, answer="只提到 Kimi")
        )
        report = await analyzer.run("AETHER", "AI", ["m1"], ["Kimi"])
        assert report.mention_rate == 0.0
        assert report.avg_mention_position == -1
        assert report.sentiment_breakdown == {"absent": 1}
        assert report.keyword_details[0]["mentioned"] is False
        assert report.keyword_details[0]["sentiment"] == "absent"


# ═══════════════ 数据类 ═══════════════
def test_probe_result_defaults():
    r = ProbeResult(keyword="kw", model="m", response="", brand_mentioned=False,
                    mention_position=-1, sentiment="absent")
    assert r.competitors_mentioned == []
    assert r.timestamp == 0.0


def test_geo_report_defaults():
    report = GeoReport(
        report_id="abc123abc123",
        brand="AETHER",
        generated_at=1.0,
        total_probes=0,
        mention_rate=0.0,
        avg_mention_position=-1,
        sentiment_breakdown={},
        keyword_details=[],
        top_competitors=[],
    )
    assert report.audit_anchor == ""
