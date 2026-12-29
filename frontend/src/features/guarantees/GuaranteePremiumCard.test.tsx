// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// The estimated and the charged premium are two figures: saving one never sends the other, and an
// estimate already there is not offered for replacement from a bill.

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', async () => (await import('./testSupport')).i18nMock(vi));
vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>();
  return { ...actual, apiGet: vi.fn(), apiPatch: vi.fn(), apiPost: vi.fn() };
});

import { apiGet, apiPatch, apiPost } from '@/shared/lib/api';
import { GuaranteePremiumCard } from './GuaranteePremiumCard';
import { makeGuarantee } from './testSupport';
import type { Guarantee } from './api';

const LINE = { markup_id: 'm-1', boq_id: 'b-1', boq_name: 'Main bill', name: 'Bond', amount: '12500.00', currency: 'AED', used_by: null };

function show(over: Partial<Guarantee>) {
  vi.mocked(apiGet).mockResolvedValue({ total: 3, items: [LINE, { ...LINE, markup_id: 'm-2', used_by: 'PB-9' }, { ...LINE, markup_id: 'm-3', currency: 'EUR' }] } as never);
  vi.mocked(apiPatch).mockResolvedValue({} as never);
  vi.mocked(apiPost).mockResolvedValue({} as never);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <GuaranteePremiumCard guarantee={makeGuarantee(over)} onError={vi.fn()} />
    </QueryClientProvider>,
  );
}

describe('GuaranteePremiumCard', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('records the charged premium without touching the estimate, and shows the difference and the origin', async () => {
    show({ premium_estimated: '12500.00', premium_actual: '13000.50', premium_source: { kind: 'pursuit_bond', name: 'BB-7' } });
    const facts = screen.getByTestId('guarantees-premium-facts').textContent ?? '';
    expect(facts).toContain('500.50');
    expect(facts).toContain('Quote from the bid, BB-7');
    fireEvent.change(screen.getByLabelText('Charged premium'), { target: { value: '13100' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(apiPatch).toHaveBeenCalledWith('/v1/guarantees/projects/p-1/guarantees/g-1', { premium_actual: '13100' }));
    expect(apiGet).not.toHaveBeenCalled();
  });

  it('claims no difference while one of the two is unknown', () => {
    show({ premium_estimated: '12500.00', premium_actual: null });
    expect(screen.queryByTestId('guarantees-premium-facts')).toBeNull();
  });

  it('offers only unused bill lines in the currency of the bond, and only while nothing is estimated', async () => {
    show({ premium_estimated: null });
    const select = (await screen.findByLabelText('Take the estimate from a bill')) as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).toEqual(['', 'm-1']);
    fireEvent.change(select, { target: { value: 'm-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/v1/guarantees/projects/p-1/guarantees/g-1/premium-from-estimate', { markup_id: 'm-1' }),
    );
  });
});
