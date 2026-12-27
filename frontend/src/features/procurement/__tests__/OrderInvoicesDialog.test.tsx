// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** An order of 144.00 invoiced with 21.20 and 124.59 is 1.79 over; other currencies are listed, never added. */
import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { OrderInvoicesDialog } from '../OrderInvoicesDialog';

const invoice = (id: string, net: string, part: object = {}) => ({
  id,
  invoice_number: `INV-${id}`,
  invoice_date: '2026-12-01',
  status: 'approved',
  currency_code: 'USD',
  net,
  tax: '0.00',
  gross: net,
  is_credit_note: false,
  counted: true,
  not_counted_reason: null,
  override_reason: null,
  ...part,
});

vi.mock('@/shared/lib/api', async (original) => ({
  ...(await original<typeof import('@/shared/lib/api')>()),
  apiGet: vi.fn(async () => ({
    po_id: 'po',
    currency_code: 'USD',
    ordered_net: '144.00',
    approved_changes_net: '0.00',
    revised_net: '144.00',
    invoiced_net: '145.79',
    remaining_net: '-1.79',
    over_by_net: '1.79',
    other_currencies: [{ currency_code: 'EUR', net: '50.00', count: 1 }],
    items: [
      invoice('1', '21.20'),
      invoice('2', '124.59', { override_reason: 'Freight' }),
      invoice('3', '50.00', { currency_code: 'EUR', counted: false, not_counted_reason: 'other_currency' }),
    ],
  })),
}));

it('shows invoiced, remaining, the overrun with its reason, and the foreign invoice apart', async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <OrderInvoicesDialog poId="po" poNumber="PO-1" onClose={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(await screen.findByTestId('order-invoiced_net')).toHaveTextContent('145.79');
  expect(screen.getByTestId('order-remaining_net')).toHaveTextContent('1.79');
  expect(screen.getByTestId('order-over')).toHaveTextContent('1.79');
  expect(screen.getByTestId('order-other-currency')).toHaveTextContent('50.00');
  expect(screen.getByText(/Freight/)).toBeInTheDocument();
});
