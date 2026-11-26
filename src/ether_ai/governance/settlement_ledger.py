"""结算账本——记录 Agent 间每一次价值交换。"""
from __future__ import annotations

import sqlite3
import time
import uuid
from pathlib import Path


class SettlementLedger:
    def __init__(self, db_path: str | Path = "settlement.db"):
        self.db_path = str(db_path)
        with sqlite3.connect(self.db_path) as conn:
            # WAL 模式：允许读写并发，避免高频结算写入阻塞只读查询（P0-2）
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("""                CREATE TABLE IF NOT EXISTS ledger (                    ref         TEXT PRIMARY KEY,                    payer       TEXT NOT NULL,                    payee       TEXT NOT NULL,                    amount      REAL NOT NULL,                    memo        TEXT,                    settled_at  REAL NOT NULL                )            """)
    def record(        self, payer: str, payee: str, amount: float, memo: str = "",    ) -> str:
        ref = f"tx-{uuid.uuid4().hex[:10]}"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(                "INSERT INTO ledger (ref, payer, payee, amount, memo, settled_at) "                "VALUES (?, ?, ?, ?, ?, ?)",                (ref, payer, payee, amount, memo, time.time()),            )
        return ref
    def balance(self, agent_id: str) -> dict:
        with sqlite3.connect(self.db_path) as conn:
            paid = conn.execute(                "SELECT COALESCE(SUM(amount),0) FROM ledger WHERE payer=?",                (agent_id,),            ).fetchone()[0]
            received = conn.execute(                "SELECT COALESCE(SUM(amount),0) FROM ledger WHERE payee=?",                (agent_id,),            ).fetchone()[0]
        return {"paid": paid, "received": received, "net": received - paid}
    def history(self, limit: int = 20) -> list[dict]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(                "SELECT ref, payer, payee, amount, memo, settled_at "                "FROM ledger ORDER BY settled_at DESC LIMIT ?",                (limit,),            ).fetchall()
        return [            {"ref": r[0], "payer": r[1], "payee": r[2],             "amount": r[3], "memo": r[4], "time": r[5]}            for r in rows        ]