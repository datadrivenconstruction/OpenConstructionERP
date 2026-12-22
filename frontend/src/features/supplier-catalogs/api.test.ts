// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The supplier-catalogs client builds the exact URLs and bodies the backend routes expect: the
// currency travels as sent (the server resolves a missing one from the project or vendor, the
// client never invents EUR), and optional query values that are empty are left off.

import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>();
  return { ...actual, apiGet: vi.fn().mockResolvedValue({}), apiPost: vi.fn().mockResolvedValue({}), apiPatch: vi.fn().mockResolvedValue({}), apiDelete: vi.fn().mockResolvedValue(undefined) };
});

import { apiDelete, apiGet, apiPatch, apiPost } from '@/shared/lib/api';
import {
  blacklistVendor,
  comparePrices,
  createVendor,
  deleteVendor,
  listCatalogItems,
  listVendors,
  rateVendor,
  suspendVendor,
} from './api';

beforeEach(() => vi.clearAllMocks());

describe('supplier catalogs client', () => {
  it('passes the vendor list filters and paging as a query string and drops empty ones', async () => {
    await listVendors({ status: 'active', country_code: 'JP', offset: 50, limit: 25 });
    const url = vi.mocked(apiGet).mock.calls[0]![0] as string;
    expect(url.startsWith('/v1/supplier-catalogs/vendors?')).toBe(true);
    for (const part of ['status=active', 'country_code=JP', 'offset=50', 'limit=25']) expect(url).toContain(part);
    await listVendors({ status: '', country_code: undefined });
    expect(vi.mocked(apiGet).mock.calls[1]![0]).not.toContain('status=');
  });

  it('searches the catalog by text and category', async () => {
    await listCatalogItems({ search: 'rebar 12', category_id: 'c-1' });
    const url = vi.mocked(apiGet).mock.calls[0]![0] as string;
    expect(url).toContain('category_id=c-1');
    expect(decodeURIComponent(url.replace(/\+/g, ' '))).toContain('search=rebar 12');
  });

  it('sends the vendor currency exactly as typed, never a default', async () => {
    await createVendor({ code: 'V-1', name: 'Tokyo Steel', currency: 'JPY', country_code: 'JP' } as never);
    expect(vi.mocked(apiPost).mock.calls[0]![0]).toBe('/v1/supplier-catalogs/vendors');
    expect(vi.mocked(apiPost).mock.calls[0]![1]).toMatchObject({ currency: 'JPY', country_code: 'JP' });
  });

  it('uses PATCH for the status moves and the reason as a query value', async () => {
    await suspendVendor('v-1', 'audit');
    await blacklistVendor('v-1');
    expect(vi.mocked(apiPatch).mock.calls[0]![0]).toBe('/v1/supplier-catalogs/vendors/v-1/suspend?reason=audit');
    expect(vi.mocked(apiPatch).mock.calls[1]![0]).toBe('/v1/supplier-catalogs/vendors/v-1/blacklist');
  });

  it('rates, compares prices and deletes on the documented routes', async () => {
    await rateVendor('v-1', 4, 'good');
    expect(vi.mocked(apiPost)).toHaveBeenCalledWith('/v1/supplier-catalogs/vendors/v-1/rating', { rating: 4, comment: 'good' });
    await comparePrices('i-1');
    expect(vi.mocked(apiGet).mock.calls[0]![0]).toBe('/v1/supplier-catalogs/catalog-items/i-1/price-comparison');
    await deleteVendor('v-1');
    expect(vi.mocked(apiDelete)).toHaveBeenCalledWith('/v1/supplier-catalogs/vendors/v-1');
  });
});
