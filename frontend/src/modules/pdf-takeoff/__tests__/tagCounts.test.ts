import { describe, expect, it } from 'vitest';
import type { TagCountsResult } from '@/features/takeoff/api';
import { mismatches, parsePageList, statusTone, suggestionsFromTagCounts } from '../tagCounts';

describe('parsePageList', () => {
  it('reads single pages and ranges, sorted and unique', () => {
    expect(parsePageList('3, 1-2, 2', 5)).toEqual([1, 2, 3]);
  });
  it('treats empty as every page', () => {
    expect(parsePageList('  ', 5)).toEqual([]);
  });
  it('rejects text and pages out of range', () => {
    expect(parsePageList('a', 5)).toBeNull();
    expect(parsePageList('4-9', 5)).toBeNull();
    expect(parsePageList('3-1', 5)).toBeNull();
  });
});

describe('reconciliation tones', () => {
  it('maps every status', () => {
    expect(statusTone('match')).toBe('ok');
    expect(statusTone('under')).toBe('warn');
    expect(statusTone('not_on_drawing')).toBe('error');
    expect(statusTone('no_schedule_qty')).toBe('muted');
  });
  it('lists only the rows that differ', () => {
    const rows = [
      { code: 'AC-3', description: '', drawing_count: 5, schedule_quantity: '5', difference: '0', status: 'match' as const },
      { code: 'QR-1', description: '', drawing_count: 3, schedule_quantity: '4', difference: '-1', status: 'under' as const },
    ];
    expect(mismatches(rows).map((r) => r.code)).toEqual(['QR-1']);
  });
});

describe('suggestionsFromTagCounts', () => {
  it('pairs each stored row with its page in page order', () => {
    const result: TagCountsResult = {
      tags: [
        {
          tag: 'AC-3',
          count: 3,
          positions: [
            { page: 2, x: 1, y: 1 },
            { page: 1, x: 5, y: 5 },
            { page: 1, x: 6, y: 6 },
          ],
          measurement_ids: ['m1', 'm2'],
        },
        { tag: 'QR-1', count: 1, positions: [{ page: 1, x: 0, y: 0 }], measurement_ids: [] },
      ],
      total: 4,
      pages_searched: [1, 2],
      truncated: false,
      schedule: [],
      reconciliation: [],
    };
    const out = suggestionsFromTagCounts(result);
    expect(out).toHaveLength(2);
    expect(out[0]).toMatchObject({ serverId: 'm1', page: 1, tag: 'AC-3' });
    expect(out[0]!.points).toHaveLength(2);
    expect(out[1]).toMatchObject({ serverId: 'm2', page: 2 });
  });
});
