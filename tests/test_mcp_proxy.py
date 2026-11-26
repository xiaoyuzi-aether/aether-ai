"""MCP 适配层测试 — tools/list、tools/call、治理拦截。"""
import importlib

import pytest
import yaml
from fastapi.testclient import TestClient


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("SETTLEMENT_DB_PATH", str(tmp_path / "settlement.db"))
    monkeypatch.setenv("POLICY_PATH", str(tmp_path / "policy.yaml"))
    (tmp_path / "policy.yaml").write_text(
        yaml.dump({"rules": [
            {"name": "approve_python",
             "tool": "python_exec",
             "effect": "require_approval",
             "reason": "x"},
        ]}, allow_unicode=True),
        encoding="utf-8",
    )
    import ether_ai.api as api_mod
    importlib.reload(api_mod)
    with TestClient(api_mod.app) as client:
        yield client


def _rpc(client, method, params=None, actor="test-agent"):
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={"X-Aether-Actor": actor},
    )


def test_mcp_list_tools(api_client):
    resp = _rpc(api_client, "tools/list")
    assert resp.status_code == 200
    tools = resp.json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"file_read", "python_exec", "geo_analyze"} <= names
    dangerous = {t["name"] for t in tools if t["annotations"]["dangerous"]}
    assert dangerous == {"file_write", "python_exec"}


def test_mcp_call_read_tool(api_client):
    resp = _rpc(api_client, "tools/call",
                {"name": "file_list", "arguments": {"path": "."}})
    result = resp.json()["result"]
    assert result["isError"] is False


def test_mcp_python_exec_requires_approval(api_client):
    resp = _rpc(api_client, "tools/call",
                {"name": "python_exec", "arguments": {"expression": "1+1"}})
    result = resp.json()["result"]
    assert result["isError"] is True
    assert result.get("requiresApproval") is True
    assert result.get("callId")


def test_mcp_unknown_tool(api_client):
    resp = _rpc(api_client, "tools/call",
                {"name": "nope", "arguments": {}})
    assert resp.json()["result"]["isError"] is True


def test_mcp_unknown_method(api_client):
    resp = _rpc(api_client, "nope/method")
    assert "error" in resp.json()


def test_real_policies_action_pattern_scoped(tmp_path):
    """action_pattern 只作用于匹配的工具名，不误伤只读工具。"""
    from ether_ai.governance import GovernanceMiddleware
    from ether_ai.governance.contracts import AgentIdentity, Decision, ToolCall

    gov = GovernanceMiddleware(
        policy_path="configs/policies.yaml",
        audit_db=tmp_path / "audit.db",
        settlement_db=tmp_path / "settlement.db",
    )
    agent = AgentIdentity(agent_id="policy-check")

    read = gov.before_tool_call(
        ToolCall(tool_name="file_list", params={"path": "."}), agent
    )
    assert read.decision == Decision.ALLOW

    write = gov.before_tool_call(
        ToolCall(tool_name="write_file", params={"path": "a.txt"}), agent
    )
    assert write.decision == Decision.REQUIRE_APPROVAL
    assert "写文件" in write.reason

    py = gov.before_tool_call(
        ToolCall(tool_name="python_exec", params={"expression": "1+1"}), agent
    )
    assert py.decision == Decision.REQUIRE_APPROVAL
    assert "python_exec" in py.reason
