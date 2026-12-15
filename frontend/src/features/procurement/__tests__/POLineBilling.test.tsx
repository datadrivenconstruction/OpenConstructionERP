// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Run:  npx vitest run src/features/procurement/__tests__/POLineBilling.test.tsx --reporter=dot
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { POLineBilling, isOverBilled } from '../POLineBilling';

const api = vi.hoisted(() => ({ apiGet: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_key: string, opts?: { defaultValue?: string }) => opts?.defaultValue ?? _key,
    i18n: { language: 'en' },
  }),
}));
vi.mock('@/shared/lib/api', () => ({ apiGet: api.apiGet }));
vi.mock('@/shared/ui/MoneyDisplay', () => ({
  MoneyDisplay: ({ amount }: { amount: string }) => <span>{amount}</span>,
}));

const row = (over: Record<string, string | null>) => ({
  po_line_id: 'l1',
  description: 'Rebar',
  scheduled: '6000.00',
  previously_invoiced: '2500.00',
  previously_paid: '0.00',
  percent_complete: '41.7',
  balance_to_complete: '3500.00',
  ...over,
});

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <POLineBilling poId="po-1" currency="USD" />
    </QueryClientProvider>,
  );
}

describe('POLineBilling', () => {
  it('shows billed-to-date and balance per order line and flags an over-billed one', async () => {
    api.apiGet.mockResolvedValue({
      po_id: 'po-1',
      lines: [row({}), row({ po_line_id: 'l2', description: 'Formwork', balance_to_complete: '-100.00' })],
    });
    mount();
    await waitFor(() => expect(screen.getAllByTestId('po-line-billing-row')).toHaveLength(2));
    expect(api.apiGet).toHaveBeenCalledWith('/v1/finance/purchase-orders/po-1/line-billing/');
    expect(screen.getByText('3500.00')).toBeTruthy();
    expect(screen.getByText('-100.00').closest('td')?.getAttribute('data-over')).toBe('true');
  });

  it('shows nothing before anything is billed', async () => {
    api.apiGet.mockResolvedValue({ po_id: 'po-1', lines: [row({ previously_invoiced: '0.00' })] });
    mount();
    await waitFor(() => expect(api.apiGet).toHaveBeenCalled());
    expect(screen.queryByTestId('po-line-billing')).toBeNull();
  });

  it('isOverBilled only past the scheduled value', () => {
    expect(isOverBilled({ balance_to_complete: '-0.001' })).toBe(false);
    expect(isOverBilled({ balance_to_complete: '-1.00' })).toBe(true);
  });
});
