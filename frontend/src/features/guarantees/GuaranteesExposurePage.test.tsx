// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <GuaranteesExposurePage />: totals stay per currency, a credit line shows how much of it is used,
// and an unreachable server is not shown as "No live guarantees".

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('react-i18next', async () => (await import('./testSupport')).i18nMock(vi));
vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (selector?: (s: { addToast: () => void }) => unknown) => {
    const state = { addToast: vi.fn() };
    return selector ? selector(state) : state;
  },
}));
vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>();
  return { ...actual, apiGet: vi.fn() };
});

import { ApiError, apiGet } from '@/shared/lib/api';
import type { Exposure } from './api';
import { GuaranteesExposurePage } from './GuaranteesExposurePage';

const EMPTY: Exposure = {
  live_count: 0,
  totals: [],
  by_bank: [],
  by_type: [],
  held: [],
  credit_lines: [],
  expiring: [],
  project_id: null,
} as unknown as Exposure;

/** Company exposure and the credit line register are two endpoints; each is answered or fails on its own. */
function serve(exposure: Exposure | Error, facilities: unknown[]) {
  vi.mocked(apiGet).mockImplementation(async (url: string) => {
    if (url.includes('/facilities')) return { items: facilities } as never;
    if (exposure instanceof Error) throw exposure;
    return exposure as never;
  });
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <GuaranteesExposurePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('GuaranteesExposurePage', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows the empty state and the credit line prompt without any data', async () => {
    serve(EMPTY, []);
    renderPage();
    expect(await screen.findByText('No live guarantees')).toBeTruthy();
    expect(screen.getByText(/No credit lines yet/)).toBeTruthy();
  });

  it('keeps two currencies as two totals and reports credit line utilisation', async () => {
    serve(
      {
      ...EMPTY,
      live_count: 3,
      totals: [
        { currency: 'AED', amount: '1500000.00' },
        { currency: 'EUR', amount: '400000.00' },
      ],
      by_bank: [{ bank: 'Emirates NBD', currency: 'AED', amount: '1500000.00' }],
      credit_lines: [
        { facility_id: 'f-1', bank_name: 'Emirates NBD', currency: 'AED', limit_amount: '2000000.00', used_amount: '1500000.00', available_amount: '500000.00', utilisation_pct: '75.0' },
      ],
    } as unknown as Exposure,
      [{ id: 'f-1', name: 'Line A', bank_name: 'Emirates NBD', currency: 'AED', limit_amount: '2000000.00', expiry_date: null, legal_entity_id: null, notes: null }],
    );
    renderPage();
    const totals = await screen.findByTestId('guarantees-totals');
    expect(totals.textContent).toMatch(/Total in AED/);
    expect(totals.textContent).toMatch(/Total in EUR/);
    expect(screen.getByText('Line A')).toBeTruthy();
    expect(document.body.textContent).toContain('(75%)');
  });

  it('shows a failure with retry rather than an empty exposure', async () => {
    serve(new ApiError(500, 'Server Error', { detail: 'down' }), []);
    renderPage();
    expect(await screen.findByText('Could not load the guarantees')).toBeTruthy();
    expect(screen.queryByText('No live guarantees')).toBeNull();
    expect(screen.getAllByText('Retry').length).toBeGreaterThan(0);
  });
});
