// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The schedule grid reads a project's bookings in one paged call. A project
// with more bookings than one page must still come back whole, or rows past
// the first 500 would show nobody booked.

import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn() };
});

import { apiGet } from '@/shared/lib/api';
import { listAssignmentsForProject } from '../api';

const mockGet = vi.mocked(apiGet);

function rows(n: number, from: number) {
  return Array.from({ length: n }, (_, i) => ({ id: `as${from + i}`, activity_id: 'a1' }));
}

beforeEach(() => mockGet.mockReset());

describe('listAssignmentsForProject', () => {
  it('reads every page until the total is reached', async () => {
    mockGet
      .mockResolvedValueOnce({ items: rows(500, 0), total: 620, offset: 0, limit: 500 })
      .mockResolvedValueOnce({ items: rows(120, 500), total: 620, offset: 500, limit: 500 });

    const all = await listAssignmentsForProject('p 1');

    expect(all).toHaveLength(620);
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(mockGet.mock.calls[0]?.[0]).toBe(
      '/v1/resources/assignments/by-project/?project_id=p%201&linked_to_activity=true&offset=0&limit=500',
    );
    expect(mockGet.mock.calls[1]?.[0]).toContain('offset=500');
  });

  it('stops on an empty page even if the total says more', async () => {
    mockGet.mockResolvedValueOnce({ items: [], total: 3, offset: 0, limit: 500 });

    expect(await listAssignmentsForProject('p1')).toEqual([]);
    expect(mockGet).toHaveBeenCalledTimes(1);
  });
});
