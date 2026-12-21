import { describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
vi.mock('@/shared/lib/api', () => ({
  apiGet: (url: string) => apiGet(url),
  apiPost: vi.fn(),
  apiPatch: vi.fn(),
  apiDelete: vi.fn(),
}));

import { fetchPermits } from '../api';

describe('HSE registers read every page', () => {
  it('keeps paging the permits route past its first page', async () => {
    const rows = Array.from({ length: 130 }, (_, i) => ({ id: `p${i}` }));
    apiGet.mockImplementation(async (url: string) => {
      const q = new URLSearchParams(url.split('?')[1]);
      const offset = Number(q.get('offset'));
      const limit = Number(q.get('limit'));
      return rows.slice(offset, offset + limit);
    });

    const permits = await fetchPermits('proj-1');

    expect(permits).toHaveLength(130);
    expect(apiGet).toHaveBeenCalledWith('/v1/hse-advanced/permits/?project_id=proj-1&limit=100&offset=100');
  });
});
