// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { expect, it, vi } from 'vitest';

const http = vi.hoisted(() => ({ apiGet: vi.fn() }));
vi.mock('@/shared/lib/api', () => ({ apiGet: http.apiGet, apiPatch: vi.fn(), apiPost: vi.fn() }));

import { companyAccountsApi } from './companyAccountsApi';

it('hands the callers the accounts out of the list envelope', async () => {
  const items = [{ id: 'c1', code: '700', title: 'Overheads', is_active: true }];
  http.apiGet.mockResolvedValue({ items, total: 1 });
  expect(await companyAccountsApi.list()).toEqual(items);
  expect(http.apiGet).toHaveBeenLastCalledWith('/v1/costmodel/company-accounts/');
  expect(await companyAccountsApi.listAll()).toEqual(items);
  expect(http.apiGet).toHaveBeenLastCalledWith('/v1/costmodel/company-accounts/?include_inactive=true');
});
