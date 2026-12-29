// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <GuaranteeDetailPage />: which lifecycle actions are offered per status, and the difference
// between "this guarantee does not exist" (404) and "the server failed" (anything else).

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

vi.mock('react-i18next', async () => (await import('./testSupport')).i18nMock(vi));
vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (selector?: (s: { addToast: () => void }) => unknown) => {
    const state = { addToast: vi.fn() };
    return selector ? selector(state) : state;
  },
}));
vi.mock('@/shared/auth/RequiresProject', () => ({
  RequiresProject: ({ children }: { children?: unknown }) => children ?? null,
}));
vi.mock('@/features/documents/api', () => ({ fetchDocuments: vi.fn().mockResolvedValue([]) }));
vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>();
  return { ...actual, apiGet: vi.fn() };
});

import { ApiError, apiGet } from '@/shared/lib/api';
import type { GuaranteeDetail } from './api';
import { GuaranteeDetailPage } from './GuaranteeDetailPage';
import { makeGuarantee } from './testSupport';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1/guarantees/g-1']}>
        <Routes>
          <Route path="/projects/:projectId/guarantees/:guaranteeId" element={<GuaranteeDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const serve = (outcome: GuaranteeDetail | Error) =>
  vi.mocked(apiGet).mockImplementation(async (url: string) => {
    if (url.includes('/premium-sources')) return { items: [], total: 0 } as never;
    if (outcome instanceof Error) throw outcome;
    return outcome as never;
  });

const detail = (over = {}): GuaranteeDetail => ({ ...makeGuarantee(over), events: [], findings: [] }) as GuaranteeDetail;

describe('GuaranteeDetailPage', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows the facts of the guarantee in its own currency', async () => {
    serve(detail({ amount: '5000', currency: 'JPY', issuer_bank: 'Mizuho' }));
    renderPage();
    expect(await screen.findByText('Mizuho')).toBeTruthy();
    expect(document.body.textContent).toMatch(/JPY|¥|￥/);
  });

  it('offers a delete only while the guarantee is still a draft', async () => {
    serve(detail({ status: 'draft' }));
    const { unmount } = renderPage();
    await screen.findByText('Draft');
    expect(screen.getAllByRole('button').some((b) => /delete/i.test(b.textContent ?? ''))).toBe(true);
    unmount();
    serve(detail({ status: 'released' }));
    renderPage();
    await screen.findByText('Released');
    expect(screen.queryAllByRole('button').some((b) => /^delete$/i.test((b.textContent ?? '').trim()))).toBe(false);
  });

  it('shows both covers of a combined bond, the face amount standing in for one left empty', async () => {
    serve(detail({ guarantee_type: 'payment_performance_bond', amount: '1000000', performance_cover: null, payment_cover: '400000', currency: 'USD' }));
    renderPage();
    const cover = async (label: string) => (await screen.findByText(label)).nextElementSibling?.textContent ?? '';
    expect(await cover('Covered for performance')).toContain('1,000,000');
    expect(await cover('Covered for payment')).toContain('400,000');
  });

  it('says not found for a 404 but a load failure for a server error', async () => {
    serve(new ApiError(404, 'Not Found', { detail: 'Guarantee not found' }));
    const { unmount } = renderPage();
    expect(await screen.findByText('Guarantee not found')).toBeTruthy();
    unmount();
    serve(new ApiError(500, 'Server Error', { detail: 'boom' }));
    renderPage();
    expect(await screen.findByText('Could not load the guarantees')).toBeTruthy();
    expect(screen.queryByText('Guarantee not found')).toBeNull();
  });
});
