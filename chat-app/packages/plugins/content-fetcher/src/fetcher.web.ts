import type { ContentFetcher, ContentItem, FetchOptions } from './fetcher.base';

function hashId(s: string): string {
  let h = 5381;
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0;
  return 'w_' + (h >>> 0).toString(36);
}

export class WebFetcher implements ContentFetcher {
  readonly id = 'web';
  readonly name = '网页正文抓取';
  private readonly backendUrl: string;

  constructor(
    backendUrl = import.meta.env.VITE_BACKEND_URL || 'http://localhost:8765',
  ) {
    this.backendUrl = backendUrl;
  }

  async fetch(options: FetchOptions = {}): Promise<ContentItem[]> {
    const urls: string[] = (options as any).urls || [];
    if (urls.length === 0) return [];
    const results: ContentItem[] = [];
    for (const url of urls.slice(0, options.limit ?? 10)) {
      try {
        const resp = await fetch(`${this.backendUrl}/retrieval/fetch`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sources: [], limit: options.limit ?? 10 }),
        });
        if (!resp.ok) continue;
        const data = await resp.json();
        for (const item of data.items || []) {
          if (item.sourceUrl === url) results.push(item);
        }
      } catch (err) {
        console.warn(`[Web] 抓取失败 ${url}:`, err);
      }
    }
    return results;
  }

  async healthCheck(): Promise<boolean> {
    try {
      const resp = await fetch(`${this.backendUrl}/health`);
      return resp.ok;
    } catch {
      return false;
    }
  }
}
