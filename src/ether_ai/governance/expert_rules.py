"""专家规则引擎——把老师傅的判断固化为 Agent 可调用的决策节点。"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class DecisionNode:
    node_id: str
    scenario: str
    condition: dict[str, Any]
    conclusion: str
    confidence: float = 0.8
    source_expert: str = ""
    created_at: float = 0.0
@dataclass
class OntologyPath:
    path_id: str
    nodes: list[DecisionNode] = field(default_factory=list)
    def evaluate(self, context: dict[str, Any]) -> list[DecisionNode]:
        triggered = []
        for node in self.nodes:
            if self._matches(node.condition, context):
                triggered.append(node)
        return triggered
    @staticmethod
    def _matches(condition: dict, ctx: dict) -> bool:
        for key, expected in condition.items():
            actual = ctx.get(key)
            if isinstance(expected, dict):
                if "gt" in expected and not (actual and actual > expected["gt"]):
                    return False
                if "lt" in expected and not (actual and actual < expected["lt"]):
                    return False
                if "in" in expected and actual not in expected["in"]:
                    return False
            elif actual != expected:
                return False
        return True
class ExpertRuleEngine:
    def __init__(self):
        self.nodes: dict[str, DecisionNode] = {}
        self.paths: dict[str, OntologyPath] = {}
    def add_node(        self, scenario: str, condition: dict[str, Any],        conclusion: str, expert: str = "", confidence: float = 0.8,    ) -> DecisionNode:
        node = DecisionNode(            node_id=uuid.uuid4().hex[:8],            scenario=scenario,            condition=condition,            conclusion=conclusion,            confidence=confidence,            source_expert=expert,            created_at=time.time(),        )
        self.nodes[node.node_id] = node
        return node
    def build_path(self, node_ids: list[str], path_id: str = "") -> OntologyPath:
        path = OntologyPath(            path_id=path_id or uuid.uuid4().hex[:8],            nodes=[self.nodes[nid] for nid in node_ids if nid in self.nodes],        )
        self.paths[path.path_id] = path
        return path
    def diagnose(self, context: dict[str, Any]) -> list[dict]:
        results = []
        for path in self.paths.values():
            triggered = path.evaluate(context)
            for node in triggered:
                results.append({                    "scenario": node.scenario,                    "conclusion": node.conclusion,                    "confidence": node.confidence,                    "expert": node.source_expert,                    "path_id": path.path_id,                })
        results.sort(key=lambda x: x["confidence"], reverse=True)
        return results
def seed_industrial_example(engine: ExpertRuleEngine) -> str:
    """注入工业设备巡检示例。"""
    n1 = engine.add_node(        scenario="振动频率异常升高",        condition={"vibration_hz": {"gt": 45}},        conclusion="优先检查轴承润滑状态，若润滑正常则检查转子动平衡",        expert="张工（20年设备维护经验）",        confidence=0.92,    )
    n2 = engine.add_node(        scenario="温度持续偏高",        condition={"temperature_c": {"gt": 85}, "duration_min": {"gt": 30}},        conclusion="降负荷至70%，同时检查冷却水流量是否低于设计值80%",        expert="张工",        confidence=0.88,    )
    n3 = engine.add_node(        scenario="电流波动超过基线15%",        condition={"current_deviation_pct": {"gt": 15}},        conclusion="怀疑绕组局部短路，停机后进行绝缘电阻测试",        expert="李工（电气专业）",        confidence=0.85,    )
    path = engine.build_path(        [n1.node_id, n2.node_id], path_id="vibration-thermal",    )
    engine.build_path([n3.node_id], path_id="electrical")
    return path.path_id