"""内容处理流水线 — SimHash 去重 + AI 摘要。"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ether_ai.retrieval.base import ContentItem

_HASH_BITS = 64
_HAMMING_THRESHOLD = 3


def _fnv1a64(text: str) -> int:
    h = 0xcbf29ce484222325
    for ch in text:
        h ^= ord(ch)
        h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return h


def _simhash(text: str) -> int:
    if len(text) < 2:
        tokens = [text or " "]
    else:
        tokens = [text[i:i + 2] for i in range(len(text) - 1)]
    weights: dict[str, int] = {}
    for t in tokens:
        weights[t] = weights.get(t, 0) + 1
    vec = [0] * _HASH_BITS
    for token, w in weights.items():
        h = _fnv1a64(token)
        for i in range(_HASH_BITS):
            bit = (h >> (_HASH_BITS - 1 - i)) & 1
            vec[i] += w if bit else -w
    fp = 0
    for i, v in enumerate(vec):
        if v >= 0:
            fp |= 1 << (_HASH_BITS - 1 - i)
    return fp


def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


@dataclass
class PipelineResult:
    items: list[ContentItem]
    dropped: int


class ContentPipeline:
    """SimHash 去重 + 可选 LLM 摘要。"""

    def __init__(self, llm_call=None):
        self.llm_call = llm_call  # async def(prompt: str) -> str
        self._seen: list[int] = []

    async def run(self, items: list[ContentItem]) -> PipelineResult:
        kept: list[ContentItem] = []
        for item in items:
            fp = _simhash(item.content or item.title)
            if any(_hamming(fp, h) <= _HAMMING_THRESHOLD for h in self._seen):
                continue
            self._seen.append(fp)
            item.simhash = f"{fp:016x}"
            if self.llm_call is not None:
                item = await self._summarize(item)
            kept.append(item)
        if len(self._seen) > 100_000:
            self._seen = self._seen[-50_000:]
        return PipelineResult(items=kept, dropped=len(items) - len(kept))

    async def _summarize(self, item: ContentItem) -> ContentItem:
        prompt = (
            "对以下内容生成 2-3 句中文摘要，并提取 3-5 个标签。"
            '严格输出 JSON: {"summary":"...","tags":[...]}。\n'
            f"标题: {item.title}\n正文: {item.content[:2000]}"
        )
        try:
            text = await self.llm_call(prompt)
            m = re.search(r"\{[\s\S]*\}", text)
            if m:
                data = json.loads(m.group())
                item.summary = data.get("summary", "")
                item.tags = list({*item.tags, *data.get("tags", [])})
        except Exception:
            pass
        return item
