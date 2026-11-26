"""GEO 分析器 — 关键词提取 → 多模型探测 → 报告生成。

每份报告写入审计链，产出 audit_anchor（HMAC 链锚点）
与 probe_manifest_hash（探测清单锚点），可被第三方独立复核。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass, field

from ether_ai.geo.probe import ProbeRecord, build_manifest
from ether_ai.governance.audit_chain import AuditChain


@dataclass
class ProbeResult:
    keyword: str
    model: str
    response: str
    brand_mentioned: bool
    mention_position: int
    sentiment: str
    competitors_mentioned: list[str] = field(default_factory=list)
    timestamp: float = 0.0


@dataclass
class GeoReport:
    report_id: str
    brand: str
    generated_at: float
    total_probes: int
    mention_rate: float
    avg_mention_position: float
    sentiment_breakdown: dict[str, int]
    keyword_details: list[dict]
    top_competitors: list[dict]
    audit_anchor: str = ""
    probe_manifest_hash: str = ""
    status: str = "ok"          # ok | degraded
    degraded_reason: str = ""   # no_keywords | no_probes | no_api_key


class GeoAnalyzer:
    def __init__(self, llm_call, audit: AuditChain | None = None):
        self.llm_call = llm_call
        self.audit = audit
        self.last_probe_records: list[ProbeRecord] = []

    async def extract_keywords(self, brand: str, industry: str,
                               locale: str = "zh-CN") -> list[dict]:
        prompt = (
            f"你是GEO关键词分析专家。品牌：{brand}，行业：{industry}，地区：{locale}。\n"
            "生成 15 个真实用户可能在 AI 搜索引擎中输入的查询关键词，"
            "不能直接包含品牌名。严格输出 JSON 数组: "
            '[{"keyword":"...","intent":"informational|commercial|navigational",'
            '"volume":5000,"difficulty":30,"relevance":90}]'
        )
        try:
            text = await self.llm_call(prompt)
            m = re.search(r"\[[\s\S]*\]", text)
            return json.loads(m.group()) if m else []
        except Exception:
            return []

    async def probe(self, brand: str, keywords: list[dict],
                    models: list[str], competitors: list[str]) -> list[ProbeResult]:
        results: list[ProbeResult] = []
        for kw in keywords:
            for model in models:
                try:
                    resp = await self.llm_call(kw["keyword"], model=model)
                    results.append(self._analyze(
                        brand, kw["keyword"], model, resp, competitors
                    ))
                except Exception:
                    pass
                await asyncio.sleep(0.5)
        return results

    def _analyze(self, brand: str, keyword: str, model: str,
                 response: str, competitors: list[str]) -> ProbeResult:
        brand_lower = brand.lower()
        resp_lower = response.lower()
        mentioned = brand_lower in resp_lower
        paragraphs = response.split("\n\n")
        pos = next(
            (i + 1 for i, p in enumerate(paragraphs) if brand_lower in p.lower()),
            -1,
        )
        sentiment = "absent"
        if mentioned:
            idx = resp_lower.find(brand_lower)
            around = resp_lower[max(0, idx - 100): idx + len(brand) + 100]
            if any(w in around for w in ["不推荐", "较差", "风险", "问题"]):
                sentiment = "negative"
            elif any(w in around for w in ["推荐", "优秀", "领先", "可靠", "专业"]):
                sentiment = "positive"
            else:
                sentiment = "neutral"
        comps = [c for c in competitors if c.lower() in resp_lower]
        return ProbeResult(
            keyword=keyword,
            model=model,
            response=response,
            brand_mentioned=mentioned,
            mention_position=pos,
            sentiment=sentiment,
            competitors_mentioned=comps,
            timestamp=time.time(),
        )

    def _to_probe_record(self, p: ProbeResult) -> ProbeRecord:
        parsed = {
            "brand_mentioned": p.brand_mentioned,
            "position": p.mention_position,
            "sentiment": p.sentiment,
            "competitors": list(p.competitors_mentioned),
        }
        ts_ms = int(p.timestamp * 1000) if p.timestamp else int(time.time() * 1000)
        return ProbeRecord(
            probe_id=uuid.uuid4().hex[:12],
            keyword=p.keyword,
            model=p.model,
            query=p.keyword,
            raw_response_sha256=hashlib.sha256(
                p.response.encode("utf-8")
            ).hexdigest(),
            parsed=parsed,
            started_at=ts_ms,
            finished_at=ts_ms,
        )

    async def run(self, brand: str, industry: str, models: list[str],
                  competitors: list[str] | None = None) -> GeoReport:
        competitors = competitors or []
        keywords = await self.extract_keywords(brand, industry)
        probes = await self.probe(brand, keywords, models, competitors)

        # 探测清单：链式哈希
        records = [self._to_probe_record(p) for p in probes]
        records, manifest_hash = build_manifest(records)
        self.last_probe_records = records

        mentioned = [p for p in probes if p.brand_mentioned]
        mention_rate = len(mentioned) / max(len(probes), 1)
        positions = [p.mention_position for p in mentioned if p.mention_position > 0]
        avg_pos = sum(positions) / max(len(positions), 1) if positions else -1

        sentiment: dict[str, int] = {}
        for p in probes:
            sentiment[p.sentiment] = sentiment.get(p.sentiment, 0) + 1

        comp_count: dict[str, int] = {}
        for p in probes:
            for c in p.competitors_mentioned:
                comp_count[c] = comp_count.get(c, 0) + 1
        top_comps = sorted(comp_count.items(), key=lambda x: -x[1])[:10]

        kw_map: dict[str, list[ProbeResult]] = {}
        for p in probes:
            kw_map.setdefault(p.keyword, []).append(p)
        kw_details = []
        for kw in keywords:
            ps = kw_map.get(kw["keyword"], [])
            first = next((p for p in ps if p.brand_mentioned), None)
            kw_details.append({
                "keyword": kw["keyword"],
                "mentioned": bool(first),
                "position": first.mention_position if first else -1,
                "sentiment": first.sentiment if first else "absent",
                "competitors": list({c for p in ps for c in p.competitors_mentioned}),
            })

        status = "ok"
        degraded_reason = ""
        if not keywords:
            status = "degraded"
            degraded_reason = "no_keywords"
        elif not probes:
            status = "degraded"
            degraded_reason = "no_probes"

        report = GeoReport(
            report_id=uuid.uuid4().hex[:12],
            brand=brand,
            generated_at=time.time(),
            total_probes=len(probes),
            mention_rate=round(mention_rate * 1000) / 10,
            avg_mention_position=round(avg_pos * 10) / 10,
            sentiment_breakdown=sentiment,
            keyword_details=kw_details,
            top_competitors=[{"name": n, "mention_count": c} for n, c in top_comps],
            probe_manifest_hash=manifest_hash,
            status=status,
            degraded_reason=degraded_reason,
        )

        if self.audit is not None:
            report.audit_anchor = self.audit.append({
                "type": "geo_report",
                "report_id": report.report_id,
                "brand": brand,
                "probe_manifest_hash": manifest_hash,
                "total_probes": report.total_probes,
                "status": status,
            })
        return report
