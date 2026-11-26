# GEO 分析

## 输入

`POST /geo/analyze`

```json
{
  "brand": "AETHER",
  "industry": "AI 聊天应用",
  "models": ["deepseek-chat"],
  "competitors": ["Kimi", "豆包"]
}
```

## 输出

`GeoReport` 含 `mention_rate`、`avg_mention_position`、
`sentiment_breakdown`、`keyword_details`、`top_competitors`、
`audit_anchor`。

## 审计锚点

`audit_anchor` 是写入审计链的哈希。任何人都可用治理控制台的
`GET /governance/audit/verify` 复核整条链；或在
`GET /governance/audit/recent` 里按 `report_id` 定位记录。
AETHER 的差异化：GEO 结论不是黑盒，是可被第三方独立复核的证据。
