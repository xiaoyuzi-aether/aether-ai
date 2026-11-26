"""成本感知调度器——电价高峰时低优先级任务自动排队。"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from enum import Enum


class Priority(str, Enum):
    CRITICAL = "critical"
    NORMAL = "normal"
    DEFERRABLE = "deferrable"
@dataclass
class ScheduledTask:
    task_id: str
    tool_name: str
    priority: Priority
    estimated_cost_usd: float
    queued_at: float = field(default_factory=time.time)
    executed_at: float | None = None
class EnergyAwareScheduler:
    def __init__(self, price_threshold_high: float = 0.15):
        self._price = 0.08
        self._threshold = price_threshold_high
        self._queue: list[ScheduledTask] = []
        self._completed: list[ScheduledTask] = []
        self._last_signal_update = time.time()
    @property
    def current_price(self) -> float:
        elapsed = time.time() - self._last_signal_update
        if elapsed > 60:
            self._price = 0.08 + 0.06 * abs(math.sin(time.time() / 300))
            self._last_signal_update = time.time()
        return self._price
    @property
    def is_peak(self) -> bool:
        return self.current_price > self._threshold
    def schedule(self, task: ScheduledTask) -> dict:
        if self.is_peak:
            if task.priority == Priority.DEFERRABLE:
                self._queue.append(task)
                return {                    "action": "queued",                    "reason": f"电价 {self.current_price:.3f}$/kWh 处于高峰，延迟执行",                    "queue_position": len(self._queue),                }
            if task.priority == Priority.NORMAL:
                return {                    "action": "require_confirmation",                    "reason": f"高峰电价下的普通任务，预估成本 ${task.estimated_cost_usd:.4f}",                    "current_price": self.current_price,                }
        task.executed_at = time.time()
        self._completed.append(task)
        return {            "action": "executed",            "reason": "电价正常，任务已执行",            "cost_usd": task.estimated_cost_usd,        }
    def drain_queue(self) -> int:
        if self.is_peak:
            return 0
        count = 0
        while self._queue:
            task = self._queue.pop(0)
            task.executed_at = time.time()
            self._completed.append(task)
            count += 1
        return count
    def stats(self) -> dict:
        return {            "current_price": round(self.current_price, 4),            "is_peak": self.is_peak,            "queued": len(self._queue),            "completed": len(self._completed),            "total_cost": round(                sum(t.estimated_cost_usd for t in self._completed), 4,            ),        }