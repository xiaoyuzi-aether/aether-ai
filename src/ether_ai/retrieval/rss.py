"""RSS/Atom 抓取器 — 标准库解析，零额外依赖。"""
from __future__ import annotations

import asyncio
import hashlib
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from ether_ai.retrieval.base import ContentItem, FetchOptions

RSS_SOURCES: dict[str, str] = {
    "hackernews": "https://hnrss.org/frontpage",
    "36kr": "https://36kr.com/feed",
    "sspai": "https://sspai.com/feed",
    "infoq_cn": "https://www.infoq.cn/feed",
    "github_trending": "https://mshibanami.github.io/GitHubTrendingRSS/daily/all.xml",
    "bbc_top": "https://feeds.bbci.co.uk/news/rss.xml",
}


def _strip_html(html: str) -> str:
    if not html:
        return ""
    s = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    s = re.sub(r"<style[\s\S]*?</style>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"),
                 ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'")):
        s = s.replace(a, b)
    return re.sub(r"\s{2,}", " ", s).strip()


def _to_ts(value: str) -> int:
    if not value:
        return 0
    try:
        dt = parsedate_to_datetime(value)
        return int(dt.timestamp() * 1000)
    except Exception:
        pass
    try:
        v = value.replace("Z", "+00:00") if value.endswith("Z") else value
        dt = datetime.fromisoformat(v)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:
        return 0


def _parse(xml_text: str, source_key: str) -> list[ContentItem]:
    root = ET.fromstring(xml_text)
    ATOM = "{http://www.w3.org/2005/Atom}"
    entries = root.findall(f".//{ATOM}entry")
    is_atom = len(entries) > 0
    if not is_atom:
        entries = root.findall("./channel/item") or root.findall("./item")

    items: list[ContentItem] = []
    for node in entries:
        if is_atom:
            title = (node.findtext(f"{ATOM}title") or "").strip()
            link_el = node.find(f"{ATOM}link")
            url = (link_el.get("href") if link_el is not None else "") or ""
            content = _strip_html(
                node.findtext(f"{ATOM}summary")
                or node.findtext(f"{ATOM}content")
                or ""
            )
            pub = node.findtext(f"{ATOM}published") or node.findtext(f"{ATOM}updated") or ""
            guid = node.findtext(f"{ATOM}id") or url
            author = (node.findtext(f"{ATOM}author/{ATOM}name") or "").strip()
        else:
            title = (node.findtext("title") or "").strip()
            url = (node.findtext("link") or node.findtext("guid") or "").strip()
            content = _strip_html(node.findtext("description") or "")
            pub = node.findtext("pubDate") or ""
            guid = node.findtext("guid") or url
            author = (node.findtext("author") or "").strip()

        item_id = hashlib.md5(f"{source_key}:{guid or title}".encode()).hexdigest()
        items.append(ContentItem(
            id=item_id,
            title=title,
            content=content,
            source=source_key,
            source_url=url,
            author=author,
            published_at=_to_ts(pub) or int(time.time() * 1000),
        ))
    return items


class RssFetcher:
    id = "rss"
    name = "RSS/Atom 订阅源"

    def __init__(self, sources: dict[str, str] | None = None):
        self.sources = sources or RSS_SOURCES

    async def fetch(self, options: FetchOptions) -> list[ContentItem]:
        targets = (
            {k: v for k, v in self.sources.items() if k in options.sources}
            if options.sources
            else self.sources
        )

        async def grab(key: str, url: str) -> list[ContentItem]:
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.get(url, headers={
                        "User-Agent": "AETHER/0.4 (+https://github.com/xiaoyuzi-aether/ether-ai)"
                    })
                    resp.raise_for_status()
                    return _parse(resp.text, key)
            except Exception:
                return []

        results: list[ContentItem] = []
        for batch in await asyncio.gather(*(grab(k, u) for k, u in targets.items())):
            results.extend(batch)

        results.sort(key=lambda x: x.published_at, reverse=True)
        limit = max(1, min(options.limit, 100))
        return results[:limit]

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get("https://hnrss.org/frontpage")
                return resp.status_code == 200
        except Exception:
            return False
