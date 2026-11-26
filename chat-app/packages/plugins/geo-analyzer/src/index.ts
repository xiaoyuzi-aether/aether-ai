import type { Kernel } from '@aether/kernel';

export default function install(kernel: Kernel) {
  const backendUrl =
    import.meta.env.VITE_BACKEND_URL || 'http://localhost:8765';

  kernel.on(
    'command:geo:run',
    async (payload: {
      brand: string;
      industry: string;
      competitors?: string[];
      locale?: string;
    }) => {
      const { brand, industry, competitors = [] } = payload;

      kernel.emit('geo:progress', {
        stage: 'analyzing',
        message: '正在运行 GEO 分析...',
      });

      try {
        const resp = await fetch(`${backendUrl}/geo/analyze`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            brand,
            industry,
            competitors,
            models: ['deepseek-chat'],
          }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const report = await resp.json();
        kernel.emit('geo:report:ready', report);
        return report;
      } catch (err: any) {
        kernel.emit('geo:progress', {
          stage: 'error',
          message: `分析失败: ${err.message}`,
        });
        throw err;
      }
    },
  );

  kernel.on(
    'command:geo:export',
    (report: any, format: 'json' | 'markdown') => {
      if (format === 'json') return JSON.stringify(report, null, 2);
      return toMarkdown(report);
    },
  );
}

function toMarkdown(report: any): string {
  const lines: string[] = [
    `# GEO 可见度报告 — ${report.brand}`,
    '',
    `生成时间：${new Date(report.generated_at * 1000).toLocaleString()}`,
    `总探测次数：${report.total_probes}`,
    `品牌提及率：**${report.mention_rate}%**`,
    `平均提及位置：第 ${report.avg_mention_position} 段`,
    '',
    `🔒 审计锚点：\`${report.audit_anchor || '未启用'}\``,
    '',
    '## 竞品排名',
    '',
    '| 竞品 | 被提及次数 |',
    '|------|-----------|',
    ...(report.top_competitors || []).map(
      (c: any) => `| ${c.name} | ${c.mention_count} |`,
    ),
    '',
    '## 关键词详情',
    '',
    '| 关键词 | 是否提及 | 位置 | 情感 | 竞品 |',
    '|--------|---------|------|------|------|',
    ...(report.keyword_details || []).map(
      (k: any) =>
        `| ${k.keyword} | ${k.mentioned ? '✅' : '❌'} | ${k.position} | ${k.sentiment} | ${(k.competitors || []).join(', ')} |`,
    ),
  ];
  return lines.join('\n');
}
