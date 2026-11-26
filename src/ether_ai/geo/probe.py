"""GEO 探测记录 — 可复核的探测清单，锚定到 audit_anchor。

报告不再只锚定聚合指标，而是锚定 probe_manifest_hash；
任何人拿 report_id 重算 manifest 即可独立验证报告是否被篡改。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass


@dataclass
class ProbeRecord:
    probe_id: str
    keyword: str
    model: str
    query: str
    raw_response_sha256: str
    parsed: dict
    started_at: int
    finished_at: int
    prev_hash: str = ""
    record_hash: str = ""

    def compute_hash(self) -> str:
        payload = {
            "probe_id": self.probe_id,
            "keyword": self.keyword,
            "model": self.model,
            "query": self.query,
            "raw_response_sha256": self.raw_response_sha256,
            "parsed": self.parsed,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "prev_hash": self.prev_hash,
        }
        canonical = json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict:
        return asdict(self)


def build_manifest(records: list[ProbeRecord]) -> tuple[list[ProbeRecord], str]:
    """链式串联，返回 (带 hash 的记录, manifest_hash)。"""
    prev = ""
    for r in records:
        r.prev_hash = prev
        r.record_hash = r.compute_hash()
        prev = r.record_hash
    return records, prev


def verify_manifest(records: list[ProbeRecord], expected_hash: str) -> bool:
    """重算链，与 expected_hash 比对。"""
    if not records:
        return expected_hash == ""
    prev = ""
    for r in records:
        if r.prev_hash != prev:
            return False
        if r.record_hash != r.compute_hash():
            return False
        prev = r.record_hash
    return prev == expected_hash
