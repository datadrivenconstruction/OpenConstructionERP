// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// The premium of a change is worked out by the server from the rate card. This screen asks, shows and records:
// nothing for a company without bond cards, the estimate and the charged premium as two separate figures.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const api = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiPut: vi.fn(), apiDelete: vi.fn() }));
vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => {} },
  useTranslation: () => ({
    t: (key: string, opts?: { defaultValue?: string }) => opts?.defaultValue ?? key,
    i18n: { language: 'en' },
  }),
}));
vi.mock('@/shared/lib/api', async (importOriginal) => ({ ...(await importOriginal<object>()), ...api }));

import { useAuthStore } from '@/stores/useAuthStore';
import { ChangeOrderBondPremium, type BondPremiumEstimate, type BondPremiumView } from './ChangeOrderBondPremium';

const URL = '/v1/changeorders/co-1/bond-premium/';
const ESTIMATE: BondPremiumEstimate = {
  currency: 'USD',
  original_sum: '1000000.00',
  change: '100000.00',
  revised_sum: '1100000.00',
  original_premium: '14500.00',
  revised_premium: '15500.00',
  premium_change: '1000.00',
  guarantee_reference: 'PPB-0001',
  rate_card: { name: 'Bond rates', issuer: 'Surety', version: 2 },
};
const VIEW: BondPremiumView = {
  currency: 'USD',
  change: '100000.00',
  instruments: [{ guarantee_id: 'g-1', reference: 'PPB-0001', guarantee_type: 'payment_performance_bond', amount: '1000000.00' }],
  cards: [{ id: 'c-1', name: 'Bond rates', issuer: 'Surety', version: 2 }],
  estimate: null,
  estimate_outdated: false,
  actual: null,
};

function show(view: BondPremiumView) {
  api.apiGet.mockResolvedValue(view);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ChangeOrderBondPremium orderId="co-1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  useAuthStore.setState({ userRole: 'editor' });
});
afterEach(() => {
  cleanup();
  useAuthStore.setState({ userRole: null });
});

describe('ChangeOrderBondPremium', () => {
  it.each([
    ['no bond rate card', { ...VIEW, cards: [] }],
    ['a change without an amount', { ...VIEW, change: '0.00' }],
    ['an answer that is not a premium', { id: 'co-1', status: 'draft' } as unknown as BondPremiumView],
  ])('shows nothing for %s', async (_name, view) => {
    const { container } = show(view);
    await waitFor(() => expect(api.apiGet).toHaveBeenCalled());
    await Promise.resolve();
    expect(container.textContent).toBe('');
  });

  it('previews from the bonded sum of the chosen bond and saves only when asked', async () => {
    show(VIEW);
    api.apiPost.mockResolvedValue(ESTIMATE);
    api.apiPut.mockResolvedValue({ ...VIEW, estimate: ESTIMATE });
    fireEvent.change(await screen.findByLabelText('Bond'), { target: { value: 'g-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Calculate' }));
    expect((await screen.findByTestId('co-premium-change')).textContent).toContain('1,000');
    const body = { card_id: 'c-1', original_sum: '1000000.00', guarantee_id: 'g-1' };
    expect(api.apiPost).toHaveBeenCalledWith(`${URL}preview/`, body);
    expect(screen.getByText('Additional premium')).toBeInTheDocument();
    expect(api.apiPut).not.toHaveBeenCalled();
    fireEvent.click(screen.getAllByRole('button', { name: 'Save' })[0]!);
    await waitFor(() => expect(api.apiPut).toHaveBeenCalledWith(URL, body));
  });

  it('drops the preview as soon as the bonded sum is changed', async () => {
    show(VIEW);
    api.apiPost.mockResolvedValue(ESTIMATE);
    const sum = await screen.findByLabelText('Bonded sum before the change');
    fireEvent.change(sum, { target: { value: '1000000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Calculate' }));
    await screen.findByTestId('co-premium-figures');
    fireEvent.change(sum, { target: { value: '900000' } });
    await waitFor(() => expect(screen.queryByTestId('co-premium-figures')).toBeNull());
  });

  it('names a reduction, warns when the change moved on, and records the charge apart', async () => {
    show({ ...VIEW, estimate: { ...ESTIMATE, premium_change: '-1000.00' }, estimate_outdated: true });
    expect(await screen.findByText('Reduced premium')).toBeInTheDocument();
    expect(screen.getByTestId('co-premium-outdated')).toBeInTheDocument();
    api.apiPut.mockResolvedValue({ ...VIEW, actual: '-950.00' });
    fireEvent.change(screen.getByLabelText('Charged premium'), { target: { value: '-950' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Save' }).at(-1)!);
    await waitFor(() => expect(api.apiPut).toHaveBeenCalledWith(`${URL}actual/`, { amount: '-950' }));
  });

  it('leaves a viewer the figures and no way to record', async () => {
    useAuthStore.setState({ userRole: 'viewer' });
    show({ ...VIEW, estimate: ESTIMATE });
    await screen.findByTestId('co-premium-figures');
    expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled();
    expect(screen.getByLabelText('Charged premium')).toBeDisabled();
  });
});
