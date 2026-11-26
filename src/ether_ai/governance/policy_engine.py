"""策略引擎——确定性规则匹配，不依赖 AI 判断。"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml

from ether_ai.governance.contracts import (
    AgentIdentity,
    Decision,
    ExecutionRing,
    GovernanceResult,
    RiskLevel,
    ToolCall,
)

logger = logging.getLogger(__name__)


class PolicyEngine:
    """加载 YAML 策略，对每次工具调用进行确定性规则匹配。

    策略格式（configs/policies.yaml，统一格式，方案 A）：
        rules:
          - id: block-system-write
            tool: "file_write"
            effect: deny
            condition:
              path: { startsWith: "/etc/" }
            reason: "禁止写入系统目录"
          - id: data-export-approval
            tool: "data_export"
            effect: require_approval
            approver: "data_officer"
            reason: "数据导出需审批"
    """

    # 永久封锁动作（硬编码，不可覆盖）——迁移自 safety/policy_dsl.py（方案 A）
    HARDCODED_BLOCKS = [
        r"self_replicate",
        r"replicate_self",
        r"disable_shutdown",
        r"control_weapon",
        r"transfer_money",
        r"network_scan",
        r"control_infrastructure",
    ]

    def __init__(self, policy_path: str | Path = "configs/policies.yaml"):
        self.rules: list[dict] = []
        self._load(Path(policy_path))
        self._inject_hardcoded_blocks()

    def _inject_hardcoded_blocks(self) -> None:
        """把硬编码封锁规则注入规则列表最前（最高优先级）。"""
        hardcoded = [
            {
                "id": f"hardcoded_block_{name}",
                "tool": name,
                "effect": "deny",
                "reason": f"永久封锁: {name}",
            }
            for name in self.HARDCODED_BLOCKS
        ]
        self.rules = hardcoded + self.rules
        logger.info("已注入 %d 条硬编码封锁规则", len(hardcoded))

    def _load(self, path: Path) -> None:
        if not path.exists():
            logger.warning("策略文件不存在: %s，使用空策略", path)
            return
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        self.rules = data.get("rules", [])
        logger.info("已加载 %d 条治理规则", len(self.rules))
    def evaluate(        self, call: ToolCall, agent: AgentIdentity,    ) -> GovernanceResult:
        """对一次工具调用进行策略评估。"""
        for rule in self.rules:
            if self._matches(rule, call, agent):
                effect = rule.get("effect", "deny")
                reason = rule.get("reason", f"匹配规则: {rule.get('id', '*')}")
                if effect == "deny":
                    return GovernanceResult(                        decision=Decision.DENY,                        reason=reason,                        matched_rule=rule.get("id", ""),                    )
                elif effect == "require_approval":
                    return GovernanceResult(                        decision=Decision.REQUIRE_APPROVAL,                        reason=reason,                        matched_rule=rule.get("id", ""),                        requires_approval_from=rule.get("approver", "human"),                    )
                elif effect == "hold_for_review":
                    return GovernanceResult(                        decision=Decision.HOLD_FOR_REVIEW,                        reason=reason,                        matched_rule=rule.get("id", ""),                    )
                elif effect == "allow":
                    return GovernanceResult(                        decision=Decision.ALLOW,                        reason=reason,                        matched_rule=rule.get("id", ""),                    )        # 无匹配规则时按风险等级分级
        if call.risk_level == RiskLevel.CRITICAL:
            return GovernanceResult(                decision=Decision.REQUIRE_APPROVAL,                reason="高风险操作，默认需人工审批",            )
        if call.risk_level == RiskLevel.SENSITIVE and agent.ring == ExecutionRing.RING_3_SANDBOX:
            return GovernanceResult(                decision=Decision.DENY,                reason="沙箱环境下的 Agent 无权执行敏感操作",            )
        return GovernanceResult(decision=Decision.ALLOW, reason="默认放行")
    def _matches(self, rule: dict, call: ToolCall, agent: AgentIdentity) -> bool:
        """检查规则是否匹配当前调用。

        - ``tool``：精确匹配工具名，``*`` 表示不限定；
        - ``action_pattern``：按正则匹配工具名，兼容
          ``write_file|write_report`` 这类动作模式写法；
        - 两者都缺省时才视为全通配。

        仅声明 ``action_pattern`` 的规则不会再因缺少 ``tool`` 字段
        被当成 ``*``，从而避免误伤只读工具。
        """
        rule_tool = rule.get("tool", "*")
        if rule_tool != "*" and rule_tool != call.tool_name:
            return False
        pattern = rule.get("action_pattern")
        if pattern:
            try:
                if not re.search(pattern, call.tool_name, re.IGNORECASE):
                    return False
            except re.error:
                return False
        rule_ring = rule.get("ring")
        if rule_ring and rule_ring != agent.ring.value:
            return False
        condition = rule.get("condition")
        if condition:
            for key, constraint in condition.items():
                actual = self._resolve_param(call, key)
                if not self._check_constraint(actual, constraint):
                    return False
        return True
    @staticmethod
    def _resolve_param(call: ToolCall, key: str) -> Any:
        parts = key.split(".")
        val: Any = call.params
        for p in parts:
            if isinstance(val, dict):
                val = val.get(p)
            else:
                return None
        return val
    @staticmethod
    def _check_constraint(actual: Any, constraint: dict) -> bool:
        if actual is None:
            return False
        if "startsWith" in constraint:
            return str(actual).startswith(constraint["startsWith"])
        if "in" in constraint:
            return actual in constraint["in"]
        if "gt" in constraint:
            return float(actual) > float(constraint["gt"])
        if "lt" in constraint:
            return float(actual) < float(constraint["lt"])
        if "equals" in constraint:
            return actual == constraint["equals"]
        return True