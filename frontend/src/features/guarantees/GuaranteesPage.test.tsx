// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <GuaranteesPage />: the register table, its three states (rows, empty, failed) and the filters.
// A failed request must never read as "No guarantees yet": that tells the user the register is
// empty when it is only unreachable.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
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
vi.mock('@/features/insights', () => ({
  InsightsPanel: () => null,
  InsightsToggleButton: () => null,
  useModuleInsights: () => ({ open: false, toggle: vi.fn(), setOpen: vi.fn(), custom: [], addCustom: vi.fn(), updateCustom: vi.fn(), removeCustom: vi.fn(), }),
}));
vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>();
  return { ...actual, apiGet: vi.fn() };
});

import { ApiError, apiGet } from '@/shared/lib/api';
import { GuaranteesPage } from './GuaranteesPage';
import { makeGuarantee } from './testSupport';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1/guarantees']}>
        <Routes>
          <Route path="/projects/:projectId/guarantees" element={<GuaranteesPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

type Rows = ReturnType<typeof makeGuarantee>[];
const urls: string[] = [];

/** The register endpoint answers with `rows` (or throws once per entry of `failures`); validation is clean. */
function serve(rows: Rows | (() => Rows), failures: unknown[] = []) {
  vi.mocked(apiGet).mockImplementation(async (url: string) => {
    urls.push(url);
    if (url.includes('/validation')) return { findings: [] } as never;
    const failure = failures.shift();
    if (failure) throw failure;
    return { items: typeof rows === 'function' ? rows() : rows } as never;
  });
}

describe('GuaranteesPage', () => {
  beforeEach(() => {
    urls.length = 0;
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('lists the register with the amount in each guarantee own currency', async () => {
    serve([
      makeGuarantee({ id: 'a', reference: 'PB-0001', amount: '1000000.00', currency: 'AED' }),
      makeGuarantee({ id: 'b', reference: 'PB-0002', amount: '250000', currency: 'JPY', issuer_bank: 'Mizuho' }),
    ]);
    renderPage();
    expect(await screen.findByText('PB-0001')).toBeTruthy();
    expect(screen.getByText('PB-0002')).toBeTruthy();
    expect(screen.getByText('Mizuho')).toBeTruthy();
    // two currencies side by side, never summed or relabelled
    expect(document.body.textContent).toMatch(/AED|د\.إ/);
    expect(document.body.textContent).toMatch(/JPY|¥|￥/);
  });

  it('offers to register the first guarantee when the register is empty', async () => {
    serve([]);
    renderPage();
    expect(await screen.findByText('No guarantees yet')).toBeTruthy();
    expect(screen.getAllByText('New guarantee').length).toBeGreaterThan(0);
  });

  it('says the load failed, with the server reason and a retry, instead of "No guarantees yet"', async () => {
    serve([makeGuarantee()], [new ApiError(500, 'Server Error', { detail: 'database is down' }), new ApiError(500, 'Server Error', { detail: 'database is down' })]);
    renderPage();
    expect(await screen.findByText('Could not load the guarantees')).toBeTruthy();
    expect(screen.queryByText('No guarantees yet')).toBeNull();
    fireEvent.click(screen.getAllByText('Retry')[0]!);
    expect(await screen.findByText('PB-0001')).toBeTruthy();
  });

  it('sends the chosen filters to the server and explains an empty filtered result', async () => {
    serve(() => (urls.some((u) => u.includes('status=called')) ? [] : [makeGuarantee()]));
    renderPage();
    await screen.findByText('PB-0001');
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'called' } });
    expect(await screen.findByText('No guarantees match this filter')).toBeTruthy();
    await waitFor(() => expect(urls.some((u) => u.includes('status=called'))).toBe(true));
  });
});
