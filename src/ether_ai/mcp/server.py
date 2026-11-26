"""MCP 兼容适配层 — 把现有 REAL_TOOLS 暴露为 JSON-RPC 工具。

不依赖官方 mcp SDK，用最小 JSON-RPC over HTTP 实现 tools/list / tools/call，
与 MCP Streamable HTTP 的核心语义兼容。治理仍在 GovernanceMiddleware 中执行。
"""
from __future__ import annotations

import asyncio

from ether_ai.agent.tools_real import REAL_TOOLS
from ether_ai.governance import GovernanceMiddleware
from ether_ai.governance.contracts import AgentIdentity, Decision, ToolCall

_DANGEROUS = {"file_write", "python_exec"}
_READ_ONLY = {"file_read", "file_list", "web_fetch", "rss_fetch"}


def _tool_schema(tool) -> dict:
    return {
        "name": tool.name,
        "description": tool.description,
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": True,
        },
        "annotations": {
            "dangerous": tool.name in _DANGEROUS,
            "readOnly": tool.name in _READ_ONLY,
        },
    }


class MCPAdapter:
    def __init__(self, gov: GovernanceMiddleware):
        self.gov = gov

    def list_tools(self) -> list[dict]:
        return [_tool_schema(t) for t in REAL_TOOLS.values()]

    async def call_tool(self, name: str, arguments: dict, actor_id: str) -> dict:
        if name not in REAL_TOOLS:
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"未知工具: {name}"}],
            }

        agent = AgentIdentity(agent_id=actor_id, trust_score=0.5)
        call = ToolCall(tool_name=name, params=arguments)
        decision = self.gov.before_tool_call(call, agent)

        if decision.decision == Decision.DENY:
            return {
                "isError": True,
                "content": [{"type": "text",
                             "text": f"GOVERNANCE_DENY: {decision.reason}"}],
            }
        if decision.decision == Decision.REQUIRE_APPROVAL:
            return {
                "isError": True,
                "content": [{"type": "text",
                             "text": f"GOVERNANCE_REQUIRE_APPROVAL: {decision.reason}"}],
                "requiresApproval": True,
                "callId": call.call_id,
            }

        tool = REAL_TOOLS[name]
        try:
            result = await asyncio.to_thread(tool.run, **arguments)
        except Exception as e:
            result = f"错误: {e}"

        self.gov.after_tool_call(call, result, agent)
        return {
            "isError": False,
            "content": [{"type": "text", "text": str(result)}],
            "transport": "mcp",
        }
