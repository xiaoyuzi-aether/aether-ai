"""AETHER HTTP API 层 — 把 AgentKernel + 检索 + GEO 暴露为 REST 服务。

启动: uvicorn ether_ai.api:app --reload --port 8765
"""
from __future__ import annotations

import asyncio
import threading

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from ether_ai.agent.kernel import AgentKernel
from ether_ai.config import build_llm_backend
from ether_ai.geo import GeoAnalyzer
from ether_ai.geo.probe import ProbeRecord, verify_manifest
from ether_ai.governance import GovernanceMiddleware
from ether_ai.governance.contracts import AgentIdentity
from ether_ai.governance.sdk import GovernanceSDK
from ether_ai.mcp import MCPAdapter
from ether_ai.memory.vector_memory import LocalVectorMemory
from ether_ai.retrieval import ContentItem, ContentPipeline, FetchOptions, RssFetcher

app = FastAPI(title="AETHER", version="0.4.0",
              description="检索 → 智能体消费 → GEO 输出 的可审计运行时")

# 全局单例
_memory = LocalVectorMemory()
_pending_approvals: dict[str, bool] = {}
_pending_events: dict[str, threading.Event] = {}
_agents_registry: dict[str, AgentIdentity] = {}
_gov = GovernanceMiddleware()
_mcp_adapter = MCPAdapter(_gov)
_geo_probe_store: dict[str, list[dict]] = {}
_geo_manifest_store: dict[str, str] = {}


async def _llm_call_async(prompt: str, model: str | None = None) -> str:
    backend = build_llm_backend()
    resp = await backend.generate(prompt)
    return resp.text


def _approver(tc) -> bool:
    ev = threading.Event()
    _pending_events[tc.tool_call_id] = ev
    _pending_approvals[tc.tool_call_id] = False
    try:
        return ev.wait(timeout=30.0) and _pending_approvals.get(
            tc.tool_call_id, False
        )
    finally:
        _pending_events.pop(tc.tool_call_id, None)


def _build_kernel(max_steps: int = 10) -> AgentKernel:
    return AgentKernel(
        max_steps=max_steps,
        llm_backend=build_llm_backend(),
        approver=_approver,
        memory=_memory,
        governance=_gov,
    )


def _item_to_dict(item: ContentItem) -> dict:
    return {
        "id": item.id,
        "title": item.title,
        "content": item.content,
        "summary": item.summary,
        "source": item.source,
        "sourceUrl": item.source_url,
        "author": item.author,
        "publishedAt": item.published_at,
        "tags": item.tags,
        "heat": item.heat,
        "simhash": item.simhash,
    }


def _dict_to_item(d: dict) -> ContentItem:
    return ContentItem(
        id=d.get("id", ""),
        title=d.get("title", ""),
        content=d.get("content", ""),
        source=d.get("source", ""),
        source_url=d.get("sourceUrl", d.get("source_url", "")),
        author=d.get("author", ""),
        published_at=int(d.get("publishedAt", d.get("published_at", 0)) or 0),
        tags=list(d.get("tags", [])),
        heat=int(d.get("heat", 0) or 0),
        summary=d.get("summary", ""),
        simhash=d.get("simhash", ""),
    )


# ── 请求模型 ─────────────────────────────────────────────
class RunRequest(BaseModel):
    task: str
    max_steps: int = 10


class ApproveRequest(BaseModel):
    tool_call_id: str
    approved: bool


class RegisterAgentRequest(BaseModel):
    agent_id: str
    display_name: str = ""
    trust_score: float = 0.5


class FetchRequest(BaseModel):
    sources: list[str] = []
    limit: int = 20


class PipelineRequest(BaseModel):
    items: list[dict] = []
    summarize: bool = False


class GeoRequest(BaseModel):
    brand: str
    industry: str
    models: list[str] = ["deepseek-chat"]
    competitors: list[str] = []


class KillSwitchRequest(BaseModel):
    reason: str
    agents: list[str] = []


class MCPRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: int | str | None = None
    method: str
    params: dict = {}


# ── 基础端点 ────────────────────────────────────────────
@app.get("/health")
def health():
    return {"status": "ok", "version": "0.4.0"}


@app.get("/tools")
def list_tools():
    k = _build_kernel()
    return {name: tool.description for name, tool in k.tools.items()}


@app.post("/run")
async def run_task(req: RunRequest):
    try:
        kernel = _build_kernel(max_steps=req.max_steps)
        report = await asyncio.to_thread(kernel.run, req.task)
        return report
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/pending-approvals")
def pending_approvals():
    return {"pending": list(_pending_approvals.keys())}


@app.post("/approve")
def approve(req: ApproveRequest):
    if req.tool_call_id not in _pending_approvals:
        raise HTTPException(status_code=404, detail="tool_call_id not pending")
    _pending_approvals[req.tool_call_id] = req.approved
    ev = _pending_events.get(req.tool_call_id)
    if ev is not None:
        ev.set()
    return {"approved": req.approved}


@app.get("/memory")
def memory_dump():
    return {
        "stats": _memory.stats(),
        "records": [r.text for r in _memory._records],
    }


# ── 检索层 API ─────────────────────────────────────────
@app.post("/retrieval/fetch")
async def retrieval_fetch(req: FetchRequest):
    fetcher = RssFetcher()
    items = await fetcher.fetch(FetchOptions(sources=req.sources, limit=req.limit))
    _gov.audit.append({
        "type": "retrieval_fetch",
        "sources": req.sources or "all",
        "count": len(items),
    })
    return {"items": [_item_to_dict(i) for i in items], "count": len(items)}


@app.post("/retrieval/pipeline")
async def retrieval_pipeline(req: PipelineRequest):
    items = [_dict_to_item(d) for d in req.items]
    pipeline = ContentPipeline(llm_call=_llm_call_async if req.summarize else None)
    result = await pipeline.run(items)
    _gov.audit.append({
        "type": "retrieval_pipeline",
        "in": len(items),
        "out": len(result.items),
        "dropped": result.dropped,
    })
    return {
        "items": [_item_to_dict(i) for i in result.items],
        "count": len(result.items),
        "dropped": result.dropped,
    }


# ── GEO API ─────────────────────────────────────────────
@app.post("/geo/analyze")
async def geo_analyze(req: GeoRequest):
    analyzer = GeoAnalyzer(llm_call=_llm_call_async, audit=_gov.audit)
    report = await analyzer.run(
        brand=req.brand,
        industry=req.industry,
        models=req.models,
        competitors=req.competitors,
    )
    # 存探测清单（生产应替换为 SQLite/对象存储）
    _geo_probe_store[report.report_id] = [
        r.to_dict() for r in analyzer.last_probe_records
    ]
    _geo_manifest_store[report.report_id] = report.probe_manifest_hash
    return report.__dict__


@app.get("/geo/report/{report_id}/probes")
def geo_report_probes(report_id: str):
    if report_id not in _geo_probe_store:
        raise HTTPException(status_code=404, detail="report not found")
    raw = _geo_probe_store[report_id]
    records = [ProbeRecord(**d) for d in raw]
    expected = _geo_manifest_store.get(report_id, "")
    verified = verify_manifest(records, expected)
    return {
        "report_id": report_id,
        "probe_manifest_hash": expected,
        "verified": verified,
        "probes": raw,
    }


# ── MCP 兼容端点 ───────────────────────────────────────
@app.post("/mcp")
async def mcp_endpoint(req: MCPRequest,
                       x_aether_actor: str = Header("anonymous")):
    if req.method == "tools/list":
        return {"jsonrpc": "2.0", "id": req.id,
                "result": {"tools": _mcp_adapter.list_tools()}}
    if req.method == "tools/call":
        name = req.params.get("name", "")
        arguments = req.params.get("arguments", {})
        result = await _mcp_adapter.call_tool(name, arguments, x_aether_actor)
        return {"jsonrpc": "2.0", "id": req.id, "result": result}
    return {"jsonrpc": "2.0", "id": req.id,
            "error": {"code": -32601, "message": f"未知方法: {req.method}"}}


# ── 治理 API ────────────────────────────────────────────
@app.get("/governance/capabilities")
def gov_capabilities():
    return GovernanceSDK(middleware=_gov).capabilities()


@app.get("/governance/audit/verify")
def gov_audit_verify():
    ok, msg = _gov.verify_audit()
    return {"ok": ok, "message": msg}


@app.get("/governance/audit/recent")
def gov_audit_recent(limit: int = 20):
    return {"recent": _gov.audit.get_recent(limit)}


@app.get("/governance/stats")
def gov_stats():
    return _gov.stats()


@app.post("/governance/kill-switch")
def gov_kill_switch(req: KillSwitchRequest):
    return _gov.on_kill_switch(req.reason, req.agents)


@app.get("/governance/settlements")
def gov_settlements():
    return {"settlements": _gov.settlement.history(100)}


@app.get("/governance/balance/{agent_id}")
def gov_balance(agent_id: str):
    return {"agent_id": agent_id, "balance": _gov.settlement.balance(agent_id)}


@app.post("/governance/agents/register")
def gov_register_agent(req: RegisterAgentRequest):
    if req.agent_id in _agents_registry:
        raise HTTPException(status_code=409, detail="agent_id already registered")
    agent = AgentIdentity(
        agent_id=req.agent_id,
        display_name=req.display_name or req.agent_id,
        trust_score=req.trust_score,
    )
    agent.assign_ring()
    _agents_registry[req.agent_id] = agent
    return {
        "agent_id": agent.agent_id,
        "display_name": agent.display_name,
        "trust_score": agent.trust_score,
        "ring": agent.ring.value,
    }


@app.get("/governance/agents")
def gov_list_agents():
    return {
        "agents": [
            {
                "agent_id": a.agent_id,
                "display_name": a.display_name,
                "trust_score": a.trust_score,
                "ring": a.ring.value,
                "violations": a.violation_count,
                "successes": a.success_count,
            }
            for a in _agents_registry.values()
        ]
    }


@app.delete("/governance/agents/{agent_id}")
def gov_unregister_agent(agent_id: str):
    if agent_id not in _agents_registry:
        raise HTTPException(status_code=404, detail="agent not found")
    del _agents_registry[agent_id]
    return {"unregistered": agent_id}
