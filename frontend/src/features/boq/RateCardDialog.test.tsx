// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { boqApi, type RateCard } from './api';
import { RateCardDialog, tiersAreValid } from './RateCardDialog';

const card: RateCard = {
  id: 'c1',
  family_id: 'f1',
  version: 2,
  name: 'Performance bond',
  issuer: 'Example Surety',
  source: 'Letter 12',
  category: 'bond',
  currency: 'USD',
  valid_from: '2026-01-01',
  valid_to: null,
  bands: [{ up_to: null, percentage: '1.5' }],
  rounding_step: '1',
  minimum_amount: '',
  notes: '',
  status: 'reviewed',
  reviewed_at: null,
  in_force: true,
};

function open(items: RateCard[], currency = 'USD') {
  vi.spyOn(boqApi, 'getRateCards').mockResolvedValue({ items, can_edit: true, can_review: true });
  const onApplied = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RateCardDialog boqId="b1" currency={currency} onClose={vi.fn()} onApplied={onApplied} />
    </QueryClientProvider>,
  );
  return onApplied;
}

afterEach(() => vi.restoreAllMocks());

describe('RateCardDialog', () => {
  it('puts the card in force on the bill', async () => {
    const apply = vi.spyOn(boqApi, 'applyRateCard').mockResolvedValue({} as never);
    const onApplied = open([card]);
    fireEvent.click(await screen.findByRole('button', { name: 'Use on this bill' }));
    await waitFor(() => expect(onApplied).toHaveBeenCalled());
    expect(apply).toHaveBeenCalledWith('b1', 'c1', undefined);
  });

  it('does not offer a draft or a card in another currency', async () => {
    open([{ ...card, id: 'c2', status: 'draft', in_force: false }, card], 'EUR');
    await screen.findAllByTestId('rate-card');
    expect(screen.queryByRole('button', { name: 'Use on this bill' })).toBeNull();
  });
});

describe('tiersAreValid', () => {
  it('wants rising limits and an open tier only at the end', () => {
    expect(tiersAreValid([{ up_to: '100000', percentage: '2,5' }, { up_to: '', percentage: '1' }])).toBe(true);
    expect(tiersAreValid([{ up_to: '', percentage: '2' }, { up_to: '5', percentage: '1' }])).toBe(false);
    expect(tiersAreValid([{ up_to: '10', percentage: '2' }, { up_to: '5', percentage: '1' }])).toBe(false);
    expect(tiersAreValid([{ up_to: '', percentage: '100' }])).toBe(false);
  });
});
