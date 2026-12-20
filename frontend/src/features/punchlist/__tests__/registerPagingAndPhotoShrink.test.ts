import { afterEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
vi.mock('@/shared/lib/api', async (orig) => ({ ...(await orig<typeof import('@/shared/lib/api')>()), apiGet }));

const { fetchAllPunchItems } = await import('../api');

afterEach(() => {
  vi.unstubAllGlobals();
  apiGet.mockReset();
});

describe('punch register reads every page', () => {
  it('walks offsets until a short page and keeps the server total', async () => {
    const rows = (n: number, from: number) => Array.from({ length: n }, (_, i) => ({ id: `p${from + i}` }));
    apiGet
      .mockResolvedValueOnce({ items: rows(100, 0), total: 230, offset: 0, limit: 100 })
      .mockResolvedValueOnce({ items: rows(100, 100), total: 230, offset: 100, limit: 100 })
      .mockResolvedValueOnce({ items: rows(30, 200), total: 230, offset: 200, limit: 100 });

    const page = await fetchAllPunchItems('proj', { status: 'open' });

    expect(page.items).toHaveLength(230);
    expect(page.total).toBe(230);
    const urls = apiGet.mock.calls.map((c) => String(c[0]));
    expect(urls[2]).toContain('offset=200');
    expect(urls.every((u) => u.includes('status=open') && u.includes('limit=100'))).toBe(true);
  });
});
