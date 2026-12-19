import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiGet = vi.fn();
vi.mock('@/shared/lib/api', () => ({
  apiGet: (...a: unknown[]) => apiGet(...a),
  apiPost: vi.fn(),
  apiPatch: vi.fn(),
  apiDelete: vi.fn(),
  triggerDownload: vi.fn(),
  extractErrorMessageFromBody: vi.fn(),
}));

import { fetchFieldReports } from '../api';

const rows = (n: number, from = 0) =>
  Array.from({ length: n }, (_, i) => ({ id: `r${from + i}` }));

describe('fetchFieldReports', () => {
  beforeEach(() => apiGet.mockReset());

  it('walks every page so a long project is not cut at the first 100 reports', async () => {
    apiGet.mockResolvedValueOnce(rows(100)).mockResolvedValueOnce(rows(100, 100)).mockResolvedValueOnce(rows(7, 200));
    const out = await fetchFieldReports('p1');
    expect(out).toHaveLength(207);
    expect(apiGet).toHaveBeenCalledTimes(3);
    expect(String(apiGet.mock.calls[1]?.[0])).toContain('offset=100');
    expect(String(apiGet.mock.calls[0]?.[0])).toContain('limit=100');
  });

  it('makes a single call when the first page is short', async () => {
    apiGet.mockResolvedValueOnce(rows(3));
    expect(await fetchFieldReports('p1')).toHaveLength(3);
    expect(apiGet).toHaveBeenCalledTimes(1);
  });
});
