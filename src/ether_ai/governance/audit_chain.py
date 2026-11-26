"""哈希链审计日志——每条记录哈希 = HMAC-SHA256/SHA256(前一条哈希 + 当前内容)。

安全设计（P1-1）：
- 支持 HMAC 签名 + 哈希链双重保护，防止外部伪造整条链。
- 密钥通过环境变量 AUDIT_HMAC_KEY 注入；未设置时回退纯 SHA256。
性能设计（P0-2 / P2-2）：
- SQLite WAL 模式：允许一个写入者 + 多个读取者并发，verify_chain 不阻塞写入。
- 批量缓冲：append 先计算哈希（依赖 prev_hash），记录进入内存缓冲，
  缓冲满后一次性 executemany 落库，减少高频场景 I/O。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any


class AuditChain:
    def __init__(
        self,
        db_path: str | Path = "audit.db",
        secret_key: str = "",
        buffer_size: int = 1,
    ):
        # 批量缓冲阈值。默认 1（即时落库）：审计记录不允许因进程退出而丢失；
        # 高频场景可显式调大（如 10）换取 I/O 合并，但须保证进程退出前 flush。
        self.db_path = str(db_path)
        # 密钥优先取环境变量 AUDIT_HMAC_KEY，其次取显式传入
        self.secret_key = os.getenv("AUDIT_HMAC_KEY", secret_key or "").encode()
        self._buffer_size = max(1, buffer_size)
        self._buffer: list[tuple[str, str, str, float]] = []
        self._init_db()

    # ── 数据库 ─────────────────────────────────────────────
    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
                    prev_hash   TEXT NOT NULL,
                    record_hash TEXT NOT NULL,
                    payload     TEXT NOT NULL,
                    created_at  REAL NOT NULL
                )
                """
            )

    # ── 哈希 ───────────────────────────────────────────────
    def _hash(self, prev_hash: str, raw: str) -> str:
        """计算记录哈希：有密钥用 HMAC-SHA256，否则 SHA256。"""
        data = (prev_hash + raw).encode("utf-8")
        if self.secret_key:
            return hmac.new(self.secret_key, data, hashlib.sha256).hexdigest()
        return hashlib.sha256(data).hexdigest()

    # ── 追加 ───────────────────────────────────────────────
    def append(self, payload: dict[str, Any]) -> str:
        """追加一条审计记录，返回该记录的哈希。缓冲满时批量落库。"""
        prev_hash = self._last_hash()
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        record_hash = self._hash(prev_hash, raw)
        self._buffer.append((prev_hash, record_hash, raw, time.time()))
        if len(self._buffer) >= self._buffer_size:
            self._flush()
        return record_hash

    def _last_hash(self) -> str:
        """取链尾哈希：优先缓冲区最后一条，其次数据库最新记录。"""
        if self._buffer:
            return self._buffer[-1][1]
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT record_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            return row[0] if row else "genesis"

    def _flush(self) -> None:
        if not self._buffer:
            return
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany(
                "INSERT INTO audit_log (prev_hash, record_hash, payload, created_at) "
                "VALUES (?, ?, ?, ?)",
                self._buffer,
            )
        self._buffer.clear()

    # ── 验证 ───────────────────────────────────────────────
    def verify_chain(self) -> tuple[bool, str]:
        """验证整条审计链的完整性（先落库缓冲，再逐条校验）。"""
        self._flush()
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT seq, prev_hash, record_hash, payload "
                "FROM audit_log ORDER BY seq"
            ).fetchall()
        prev = "genesis"
        for seq, stored_prev, stored_hash, payload in rows:
            if stored_prev != prev:
                return False, f"第 {seq} 条记录的 prev_hash 不匹配"
            expected = self._hash(prev, payload)
            if expected != stored_hash:
                return False, f"第 {seq} 条记录的哈希被篡改"
            prev = stored_hash
        return True, f"审计链完整，共 {len(rows)} 条记录"

    # ── 查询 ───────────────────────────────────────────────
    def get_recent(self, limit: int = 20) -> list[dict]:
        self._flush()
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT seq, record_hash, payload, created_at "
                "FROM audit_log ORDER BY seq DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "seq": r[0],
                "hash": r[1][:16] + "...",
                "payload": json.loads(r[2]),
                "time": r[3],
            }
            for r in rows
        ]

    def count(self) -> int:
        """审计记录总数（含缓冲区）。"""
        self._flush()
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
