"""检索层数据契约 — 与前端 ContentItem 字段一一对应。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class ContentItem:
    id: str
    title: str
    content: str
    source: str
    source_url: str = ""
    author: str = ""
    published_at: int = 0
    tags: list[str] = field(default_factory=list)
    heat: int = 0
    summary: str = ""
    simhash: str = ""


@dataclass
class FetchOptions:
    limit: int = 20
    since: int = 0
    keyword: str = ""
    sources: list[str] = field(default_factory=list)


class ContentFetcher(Protocol):
    id: str
    name: str

    async def fetch(self, options: FetchOptions) -> list[ContentItem]: ...
    async def health_check(self) -> bool: ...
