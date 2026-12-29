// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { apiGet } from '@/shared/lib/api';
import { completionApi } from './completionApi';

vi.mock('@/shared/lib/api', () => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiPut: vi.fn() }));

describe('completionApi.forProject', () => {
  beforeEach(() => vi.mocked(apiGet).mockReset());

  it('reads every page, so no contract is left out', async () => {
    const all = Array.from({ length: 101 }, (_, i) => ({ code: `C-${i}` }));
    vi.mocked(apiGet)
      .mockResolvedValueOnce({ items: all.slice(0, 100), total: 101 })
      .mockResolvedValueOnce({ items: all.slice(100), total: 101 });
    expect(await completionApi.forProject('p1')).toEqual(all);
    expect(vi.mocked(apiGet).mock.calls[1]?.[0]).toContain('offset=100');
  });

  it('stops when no contract states a date', async () => {
    vi.mocked(apiGet).mockResolvedValue({ items: [], total: 0 });
    expect(await completionApi.forProject('p1')).toEqual([]);
    expect(apiGet).toHaveBeenCalledTimes(1);
  });
});
