"""检索层单测 — SimHash 去重、流水线摘要、RSS/Atom 解析与抓取兜底。

覆盖 retrieval/base.py、retrieval/pipeline.py、retrieval/rss.py 的主要分支，
全部离线（抓取路径用 FakeClient 替身，不触网）。
"""
from __future__ import annotations

import httpx
import pytest

from ether_ai.retrieval import (
    ContentItem,
    ContentPipeline,
    FetchOptions,
    RssFetcher,
)
from ether_ai.retrieval import rss as rss_mod
from ether_ai.retrieval.pipeline import _hamming, _simhash


# ═══════════════ 数据契约 ═══════════════
def test_content_item_defaults():
    item = ContentItem(id="i1", title="标题", content="正文", source="test")
    assert item.source_url == ""
    assert item.author == ""
    assert item.published_at == 0
    assert item.tags == []
    assert item.heat == 0
    assert item.summary == ""
    assert item.simhash == ""


def test_fetch_options_defaults():
    opts = FetchOptions()
    assert opts.limit == 20
    assert opts.since == 0
    assert opts.keyword == ""
    assert opts.sources == []


# ═══════════════ SimHash ═══════════════
class TestSimHash:
    def test_same_text_same_fingerprint(self):
        assert _simhash("以太弥漫，未知可及") == _simhash("以太弥漫，未知可及")

    def test_different_text_differs(self):
        a = _simhash("以太弥漫，未知可及。检索进入，智能体消费，GEO 输出。")
        b = _simhash("今天天气晴朗，适合出门散步，顺便买点水果回家。")
        assert _hamming(a, b) > 3

    def test_short_text_paths(self):
        # 单字符走 tokens=[text] 分支，空串走占位分支
        assert isinstance(_simhash("a"), int)
        assert isinstance(_simhash(""), int)

    def test_hamming_identity(self):
        fp = _simhash("审计链完整，共 4 条记录")
        assert _hamming(fp, fp) == 0

    def test_fingerprint_is_64bit(self):
        assert 0 <= _simhash("anything") < (1 << 64)


# ═══════════════ 内容流水线 ═══════════════
def _mk_item(text: str, title: str = "标题", source: str = "test") -> ContentItem:
    return ContentItem(id="x", title=title, content=text, source=source)


class TestContentPipeline:
    @pytest.mark.asyncio
    async def test_dedup_identical_items(self):
        pipeline = ContentPipeline()
        items = [
            _mk_item("以太弥漫，未知可及。检索进入，智能体消费，GEO 输出。"),
            _mk_item("以太弥漫，未知可及。检索进入，智能体消费，GEO 输出。"),
        ]
        result = await pipeline.run(items)
        assert len(result.items) == 1
        assert result.dropped == 1
        assert len(result.items[0].simhash) == 16

    @pytest.mark.asyncio
    async def test_keeps_distinct_items(self):
        pipeline = ContentPipeline()
        items = [
            _mk_item("以太弥漫，未知可及。检索进入，智能体消费，GEO 输出。"),
            _mk_item("今天天气晴朗，适合出门散步，顺便买点水果回家。"),
            _mk_item("docker 容器重启后数据不丢，因为挂载了 volume 卷。"),
        ]
        result = await pipeline.run(items)
        assert len(result.items) == 3
        assert result.dropped == 0

    @pytest.mark.asyncio
    async def test_summarize_with_llm(self):
        async def fake_llm(prompt: str) -> str:
            return '好的：{"summary":"两句话摘要","tags":["ai","geo"]}'

        pipeline = ContentPipeline(llm_call=fake_llm)
        items = [_mk_item("以太弥漫，未知可及。检索进入，智能体消费，GEO 输出。")]
        result = await pipeline.run(items)
        assert result.items[0].summary == "两句话摘要"
        assert {"ai", "geo"} <= set(result.items[0].tags)

    @pytest.mark.asyncio
    async def test_summarize_tolerates_llm_error(self):
        async def broken_llm(prompt: str) -> str:
            raise RuntimeError("llm down")

        pipeline = ContentPipeline(llm_call=broken_llm)
        items = [_mk_item("以太弥漫，未知可及。检索进入，智能体消费，GEO 输出。")]
        result = await pipeline.run(items)
        assert result.items[0].summary == ""
        assert len(result.items) == 1

    @pytest.mark.asyncio
    async def test_summarize_tolerates_non_json(self):
        async def plain_llm(prompt: str) -> str:
            return "这里没有结构化输出"

        pipeline = ContentPipeline(llm_call=plain_llm)
        items = [_mk_item("以太弥漫，未知可及。检索进入，智能体消费，GEO 输出。")]
        result = await pipeline.run(items)
        assert result.items[0].summary == ""

    @pytest.mark.asyncio
    async def test_empty_input(self):
        result = await ContentPipeline().run([])
        assert result.items == []
        assert result.dropped == 0


# ═══════════════ XML 解析 ═══════════════
RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Test Feed</title>
  <item>
    <title>第一条新闻</title>
    <link>https://example.com/a</link>
    <description><![CDATA[<p>正文 <b>加粗</b> 内容</p>]]></description>
    <pubDate>Mon, 01 Jan 2024 00:00:00 GMT</pubDate>
    <guid>https://example.com/a</guid>
    <author>alice</author>
  </item>
  <item>
    <title>第二条新闻</title>
    <link>https://example.com/b</link>
    <description>纯文本</description>
    <pubDate>Tue, 02 Jan 2024 00:00:00 GMT</pubDate>
    <guid>https://example.com/b</guid>
    <author>bob</author>
  </item>
</channel></rss>"""

ATOM_XML = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Feed</title>
  <entry>
    <title>原子条目</title>
    <link href="https://example.com/atom1"/>
    <summary>摘要文本 &lt;em&gt;斜体&lt;/em&gt;</summary>
    <published>2024-01-03T10:00:00Z</published>
    <id>urn:uuid:1234</id>
    <author><name>bob</name></author>
  </entry>
</feed>"""


class TestParse:
    def test_parse_rss_items(self):
        items = rss_mod._parse(RSS_XML, "test")
        assert len(items) == 2
        assert items[0].title == "第一条新闻"
        assert items[0].source_url == "https://example.com/a"
        assert items[0].author == "alice"
        assert items[0].source == "test"
        assert "加粗" in items[0].content
        assert "<b>" not in items[0].content

    def test_parse_atom_entry(self):
        items = rss_mod._parse(ATOM_XML, "atom")
        assert len(items) == 1
        item = items[0]
        assert item.title == "原子条目"
        assert item.source_url == "https://example.com/atom1"
        assert item.author == "bob"
        assert "<em>" not in item.content
        assert item.published_at == 1704276000000

    def test_item_id_is_stable(self):
        a = rss_mod._parse(RSS_XML, "test")[0].id
        b = rss_mod._parse(RSS_XML, "test")[0].id
        assert a == b
        assert len(a) == 32  # md5 hex

    def test_parse_empty_feed(self):
        xml = '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'
        assert rss_mod._parse(xml, "empty") == []

    def test_parse_missing_fields(self):
        xml = """<rss version="2.0"><channel><item>
            <title>只有标题</title>
        </item></channel></rss>"""
        items = rss_mod._parse(xml, "min")
        assert len(items) == 1
        assert items[0].content == ""
        assert items[0].source_url == ""
        assert items[0].published_at > 0  # 缺失时间回退为当前时间

    def test_strip_html_entities(self):
        text = rss_mod._strip_html("<p>a &amp; b</p><script>x=1</script>&nbsp;c")
        assert "a & b" in text
        assert "x=1" not in text
        assert "c" in text


class TestToTs:
    def test_rfc822(self):
        assert rss_mod._to_ts("Mon, 01 Jan 2024 00:00:00 GMT") == 1704067200000

    def test_iso_with_tz(self):
        assert rss_mod._to_ts("2024-01-03T10:00:00Z") == 1704276000000

    def test_iso_naive_as_utc(self):
        assert rss_mod._to_ts("2024-01-03T10:00:00") == 1704276000000

    def test_invalid_returns_zero(self):
        assert rss_mod._to_ts("not-a-date") == 0
        assert rss_mod._to_ts("") == 0


# ═══════════════ 抓取（离线替身） ═══════════════
class _FakeResponse:
    def __init__(self, text: str = "", status_code: int = 200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("bad status", request=None, response=None)


class _FakeClient:
    def __init__(self, text: str = "", status_code: int = 200, exc: Exception | None = None):
        self._text = text
        self._status = status_code
        self._exc = exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, headers=None):
        if self._exc is not None:
            raise self._exc
        return _FakeResponse(self._text, self._status)


def _patch_client(monkeypatch, **kwargs):
    monkeypatch.setattr(rss_mod.httpx, "AsyncClient", lambda *a, **k: _FakeClient(**kwargs))


class TestRssFetcher:
    @pytest.mark.asyncio
    async def test_fetch_parses_and_limits(self, monkeypatch):
        _patch_client(monkeypatch, text=RSS_XML)
        fetcher = RssFetcher(sources={"fake": "https://example.com/rss"})
        items = await fetcher.fetch(FetchOptions(sources=["fake"], limit=1))
        assert len(items) == 1
        # 按 published_at 倒序，第二条（1/2）在前
        assert items[0].title == "第二条新闻"

    @pytest.mark.asyncio
    async def test_fetch_all_sources_when_unspecified(self, monkeypatch):
        _patch_client(monkeypatch, text=RSS_XML)
        fetcher = RssFetcher(sources={"fake": "https://example.com/rss"})
        items = await fetcher.fetch(FetchOptions(limit=5))
        assert len(items) == 2

    @pytest.mark.asyncio
    async def test_fetch_network_error_returns_empty(self, monkeypatch):
        _patch_client(monkeypatch, exc=httpx.ConnectError("boom"))
        fetcher = RssFetcher(sources={"fake": "https://example.com/rss"})
        assert await fetcher.fetch(FetchOptions(sources=["fake"])) == []

    @pytest.mark.asyncio
    async def test_fetch_http_error_returns_empty(self, monkeypatch):
        _patch_client(monkeypatch, text="<rss/>", status_code=500)
        fetcher = RssFetcher(sources={"fake": "https://example.com/rss"})
        assert await fetcher.fetch(FetchOptions(sources=["fake"])) == []

    @pytest.mark.asyncio
    async def test_fetch_bad_xml_returns_empty(self, monkeypatch):
        _patch_client(monkeypatch, text="<not-xml")
        fetcher = RssFetcher(sources={"fake": "https://example.com/rss"})
        assert await fetcher.fetch(FetchOptions(sources=["fake"])) == []

    @pytest.mark.asyncio
    async def test_fetch_unknown_source_yields_empty(self):
        fetcher = RssFetcher(sources={"fake": "https://example.com/rss"})
        assert await fetcher.fetch(FetchOptions(sources=["nope"])) == []

    @pytest.mark.asyncio
    async def test_limit_clamped_to_range(self, monkeypatch):
        _patch_client(monkeypatch, text=RSS_XML)
        fetcher = RssFetcher(sources={"fake": "https://example.com/rss"})
        items = await fetcher.fetch(FetchOptions(sources=["fake"], limit=0))
        assert len(items) == 1  # limit 下限按 1 处理

    @pytest.mark.asyncio
    async def test_health_check_true(self, monkeypatch):
        _patch_client(monkeypatch, text="ok", status_code=200)
        assert await RssFetcher().health_check() is True

    @pytest.mark.asyncio
    async def test_health_check_false_on_error(self, monkeypatch):
        _patch_client(monkeypatch, exc=httpx.ConnectError("boom"))
        assert await RssFetcher().health_check() is False
