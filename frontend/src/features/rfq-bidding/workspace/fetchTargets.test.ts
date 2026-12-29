import { beforeEach, describe, expect, it, vi } from 'vitest';

const { apiGet } = vi.hoisted(() => ({ apiGet: vi.fn() }));
vi.mock('@/shared/lib/api', async (load) => ({ ...(await load<typeof import('@/shared/lib/api')>()), apiGet }));

import { fetchTargets } from './api';

describe('fetchTargets', () => {
  beforeEach(() => {
    apiGet.mockReset();
  });

  it('reads every page of the envelope', async () => {
    const all = Array.from({ length: 130 }, (_, i) => ({ kind: 'rfq', id: `r${i}`, title: `R ${i}`, status: 'draft', via_addendum: false }));
    apiGet.mockImplementation(async (path: string) => {
      const query = new URLSearchParams(path.split('?')[1]);
      const offset = Number(query.get('offset'));
      const limit = Number(query.get('limit'));
      return { items: all.slice(offset, offset + limit), total: all.length, offset, limit };
    });

    expect(await fetchTargets('b1')).toEqual(all);
    expect(apiGet).toHaveBeenCalledTimes(2);
  });
});
