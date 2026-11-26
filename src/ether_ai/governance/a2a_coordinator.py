"""A2A 协调层——Agent 间结构化消息传递与自动结算。"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from ether_ai.governance.settlement_ledger import SettlementLedger


@dataclass
class A2AMessage:
    msg_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    sender_id: str = ""
    receiver_id: str = ""
    intent: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    requires_response: bool = True
    settlement_ref: str = ""
    timestamp: float = field(default_factory=time.time)
@dataclass
class A2AResponse:
    msg_id: str = ""
    responder_id: str = ""
    status: str = "ok"
    payload: dict[str, Any] = field(default_factory=dict)
    settlement_amount: float = 0.0
class A2ACoordinator:
    def __init__(self, settlement_ledger: SettlementLedger):
        self._mailboxes: dict[str, list[A2AMessage]] = {}
        self.settlement = settlement_ledger
        self._history: list[tuple[A2AMessage, A2AResponse | None]] = []
    def register(self, agent_id: str) -> None:
        self._mailboxes.setdefault(agent_id, [])
    def send(self, msg: A2AMessage) -> A2AMessage:
        self._mailboxes.setdefault(msg.receiver_id, []).append(msg)
        self._history.append((msg, None))
        return msg
    def respond(self, original: A2AMessage, resp: A2AResponse) -> str:
        """响应一条消息，并自动生成结算记录。"""
        self._history.append((original, resp))
        if resp.settlement_amount > 0:
            ref = self.settlement.record(                payer=original.receiver_id,                payee=original.sender_id,                amount=resp.settlement_amount,                memo=f"intent={original.intent}, msg={original.msg_id}",            )
            return ref
        return ""
    def get_conversation(self, agent_id: str) -> list[dict]:
        result = []
        for msg, resp in self._history:
            if msg.sender_id == agent_id or msg.receiver_id == agent_id:
                result.append({                    "msg_id": msg.msg_id,                    "from": msg.sender_id,                    "to": msg.receiver_id,                    "intent": msg.intent,                    "payload": msg.payload,                    "response_status": resp.status if resp else "pending",                    "settled": resp.settlement_amount if resp else 0.0,                })
        return result