// The purchase-order and goods-receipt lists read every page of the project,
// not the first 50, so an order past the first page is listed and counted.

import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn() };
});

import { apiGet } from '@/shared/lib/api';
import { fetchGoodsReceiptPage, fetchPOPage } from './ProcurementPage';

const mockGet = vi.mocked(apiGet);

function register(prefix: string, count: number) {
  const rows = Array.from({ length: count }, (_, i) => ({ id: `${prefix}-${i}`, vendor_contact_id: null }));
  mockGet.mockImplementation((path: string) => {
    const url = new URL(path, 'http://x');
    const offset = Number(url.searchParams.get('offset') ?? 0);
    const limit = Number(url.searchParams.get('limit') ?? 50);
    return Promise.resolve({ items: rows.slice(offset, offset + limit), total: count, offset, limit });
  });
}

describe('procurement lists read every page', () => {
  beforeEach(() => mockGet.mockReset());

  it('lists all 230 purchase orders of a project', async () => {
    register('po', 230);
    const page = await fetchPOPage('p1');
    expect(page.items).toHaveLength(230);
    expect(page.total).toBe(230);
    expect(mockGet.mock.calls.every(([p]) => String(p).startsWith('/v1/procurement/?project_id=p1&'))).toBe(true);
  });

  it('lists all 120 goods receipts of a project', async () => {
    register('gr', 120);
    const page = await fetchGoodsReceiptPage('p1');
    expect(page.items).toHaveLength(120);
    expect(page.total).toBe(120);
  });
});
