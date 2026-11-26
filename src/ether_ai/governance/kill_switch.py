"""全局终止开关——一键终止所有会话，参考 Saga 补偿。"""
from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)
class KillSwitch:
    def __init__(self):
        self._active: bool = False
        self._terminated_agents: set[str] = set()
        self._compensation_log: list[dict] = []
    @property
    def is_active(self) -> bool:
        return self._active
    def activate(self, reason: str, agents: list[str] | None = None) -> dict:
        """激活终止开关。返回补偿报告。"""
        self._active = True
        targets = agents or []
        for aid in targets:
            self._terminated_agents.add(aid)
            self._compensation_log.append({                "agent_id": aid,                "action": "compensated",                "reason": reason,                "timestamp": time.time(),            })
        logger.critical(            "KILL SWITCH 已激活 | 原因: %s | 终止 Agent: %s", reason, targets,        )
        return {            "kill_switch_active": True,            "terminated_agents": list(self._terminated_agents),            "compensation_steps": len(self._compensation_log),        }
    def is_terminated(self, agent_id: str) -> bool:
        return self._active and agent_id in self._terminated_agents
    def reset(self) -> None:
        self._active = False
        self._terminated_agents.clear()
        self._compensation_log.clear()