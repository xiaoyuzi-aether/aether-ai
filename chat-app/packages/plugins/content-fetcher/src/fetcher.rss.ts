import type { ContentFetcher, ContentItem, FetchOptions } from './fetcher.base';

export class RssFetcher implements ContentFetcher {
  readonly id = 'rss';
  readonly name = 'RSS/Atom 订阅源';
  private readonly backendUrl: string;

  constructor(
    backendUrl = import.meta.env.VITE_BACKEND_URL || 'http://localhost:8765',
  ) {
    this.backendUrl = backendUrl;
  }

  async fetch(options: FetchOptions = {}): Promise<ContentItem[]> {
    const limit = options.limit ?? 20;
    try {
      const resp = await fetch(`${this.backendUrl}/retrieval/fetch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sources: (options as any).sources || [],
          limit,
        }),
      });
      if (!resp.ok) return [];
      const data = await resp.json();
      return (data.items || []) as ContentItem[];
    } catch (err) {
      console.warn('[RSS] 后端抓取失败:', err);
      return [];
    }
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
