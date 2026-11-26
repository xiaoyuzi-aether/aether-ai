# 检索层

## 数据契约

`ContentItem` 字段：`id` / `title` / `content` / `source` / `source_url` / `author` / `published_at`(ms) / `tags` / `heat` / `summary` / `simhash`。

## 扩展新源

实现 `ContentFetcher` 协议（见 `retrieval/base.py`），注册到 `RssFetcher.sources` 或新建独立类，然后在 `api.py` 的 `/retrieval/fetch` 里替换或分流。

## 审计

每次 `/retrieval/fetch`、`/retrieval/pipeline` 调用都会往治理审计链写
一条 `retrieval_fetch` / `retrieval_pipeline` 记录，可用 `GET /governance/audit/recent` 查询。
