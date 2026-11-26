"""真实外部工具集 — 文件 / HTTP / 代码执行 / 检索 / GEO。"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import httpx

from ether_ai.agent.kernel import BaseTool


def _run_async(coro):
    """在同步工具上下文里跑 async，兼容已有 event loop。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class FileReadTool(BaseTool):
    name = "file_read"
    description = "读取本地文件。参数: path"

    def run(self, path: str = "", **kwargs) -> str:
        try:
            text = Path(path).read_text(encoding="utf-8")
            return f"读取 {path}（{len(text)} 字符）:\n{text[:500]}"
        except Exception as e:
            return f"错误: 无法读取 {path}: {e}"


class FileWriteTool(BaseTool):
    name = "file_write"
    description = "写入本地文件。参数: path, content"

    def run(self, path: str = "", content: str = "", **kwargs) -> str:
        try:
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return f"已写入 {path}（{len(content)} 字符）"
        except Exception as e:
            return f"错误: 无法写入 {path}: {e}"


class FileListTool(BaseTool):
    name = "file_list"
    description = "列出目录。参数: path（默认当前目录）"

    def run(self, path: str = ".", **kwargs) -> str:
        try:
            entries = sorted(os.listdir(path or "."))
            return f"{path or '.'} 下 {len(entries)} 项:\n" + "\n".join(
                f"  {e}" for e in entries[:30]
            )
        except Exception as e:
            return f"错误: {e}"


class WebFetchTool(BaseTool):
    name = "web_fetch"
    description = "HTTP GET 抓取网页。参数: url"

    def run(self, url: str = "", **kwargs) -> str:
        if not url.startswith(("http://", "https://")):
            return f"错误: 非法 URL '{url}'"
        try:
            with httpx.Client(timeout=10.0, follow_redirects=True) as client:
                r = client.get(url)
                return f"GET {url} → {r.status_code}（{len(r.text)} 字符）:\n{r.text[:500]}"
        except Exception as e:
            return f"错误: 抓取失败: {e}"


class PythonExecTool(BaseTool):
    """沙箱执行 Python 表达式 — 委托给 agent/sandbox.py 的子进程隔离实现。"""
    name = "python_exec"
    description = "沙箱执行 Python 表达式。参数: expression"

    def run(self, expression: str = "", **kwargs) -> str:
        from ether_ai.agent.sandbox import run_expression
        return run_expression(expression)


class RssFetchTool(BaseTool):
    name = "rss_fetch"
    description = "从 RSS/Atom 源抓取最新内容。参数: sources(list), limit(int)"

    def run(self, sources: list[str] | None = None, limit: int = 10, **kwargs) -> str:
        from ether_ai.retrieval import FetchOptions, RssFetcher

        async def _go():
            return await RssFetcher().fetch(
                FetchOptions(sources=sources or [], limit=limit)
            )

        items = _run_async(_go())
        lines = [f"- [{i.source}] {i.title} ({i.source_url})" for i in items[:limit]]
        return f"抓取 {len(items)} 条:\n" + "\n".join(lines)


class GeoAnalyzeTool(BaseTool):
    name = "geo_analyze"
    description = "对品牌做 GEO 可见度分析。参数: brand, industry, competitors(list)"

    def run(self, brand: str = "", industry: str = "",
            competitors: list[str] | None = None, **kwargs) -> str:
        from ether_ai.config import build_llm_backend
        from ether_ai.geo import GeoAnalyzer
        from ether_ai.governance import GovernanceMiddleware

        gov = GovernanceMiddleware()
        backend = build_llm_backend()

        async def _llm(prompt: str, model: str | None = None) -> str:
            resp = await backend.generate(prompt)
            return resp.text

        analyzer = GeoAnalyzer(llm_call=_llm, audit=gov.audit)
        report = _run_async(
            analyzer.run(brand, industry, ["deepseek-chat"], competitors or [])
        )
        return (
            f"GEO 报告 {report.report_id}: 提及率 {report.mention_rate}%, "
            f"平均位置 {report.avg_mention_position}, "
            f"状态 {report.status}, "
            f"审计锚点 {report.audit_anchor[:16]}..., "
            f"探测清单锚点 {report.probe_manifest_hash[:16]}..."
        )


REAL_TOOLS: dict[str, BaseTool] = {
    "file_read": FileReadTool(),
    "file_write": FileWriteTool(),
    "file_list": FileListTool(),
    "web_fetch": WebFetchTool(),
    "python_exec": PythonExecTool(),
    "rss_fetch": RssFetchTool(),
    "geo_analyze": GeoAnalyzeTool(),
}
