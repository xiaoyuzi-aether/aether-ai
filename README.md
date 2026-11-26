# AETHER — 检索到 GEO 的可审计智能体运行时

AETHER 是一条 **检索 → 智能体消费 → GEO 输出** 的可追溯链路：

- **检索**：RSS/Atom 多源抓取 + SimHash 语义去重
- **消费**：感知 → 规划 → 执行 → 反思 智能体循环（内核可插拔）
- **输出**：GEO 品牌可见度分析，每份报告带审计锚点

每一环都写入 HMAC 审计链，任何一份 GEO 报告都能被第三方用
`GET /governance/audit/verify` 独立复核——这是 AETHER 与黑盒 GEO 工具最本质的差异。

## 快速开始

```bash
pip install -e ".[dev,retrieval]"
uvicorn ether_ai.api:app --port 8765
# 访问 http://localhost:8765/docs
```

## 目录

| 路径 | 内容 |
|------|------|
| `src/ether_ai/agent/` | 智能体内核（感知/规划/执行/反思） |
| `src/ether_ai/retrieval/` | RSS 抓取 + SimHash 去重 + AI 摘要 |
| `src/ether_ai/geo/` | GEO 品牌可见度分析器 |
| `src/ether_ai/governance/` | 审计链 + 策略引擎 + 结算 + KillSwitch |
| `site/` | 主站 + 架构页 + 治理控制台 |
| `chat-app/` | 对话 UI（微内核 + 插件） |

## 三个可观测端点

```bash
curl -X POST localhost:8765/retrieval/fetch -d '{"sources":["36kr"],"limit":10}'
curl -X POST localhost:8765/geo/analyze -d '{"brand":"AETHER","industry":"AI"}'
curl localhost:8765/governance/audit/verify
```

## 许可证

Apache-2.0
