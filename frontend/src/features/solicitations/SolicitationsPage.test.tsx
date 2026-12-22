import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SolicitationsPage } from './SolicitationsPage';
import { solicitationsApi, type Solicitation } from './api';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, second?: string | { defaultValue?: string }) =>
      typeof second === 'string' ? second : (second?.defaultValue ?? key),
  }),
}));
vi.mock('@/shared/ui/PageHeader', () => ({ PageHeader: () => <div /> }));

const row = (currency: string): Solicitation => ({
  id: 's1',
  title: 'Water main',
  owner_name: 'City',
  currency,
  status: 'screening',
  estimating_approved_at: null,
  bid_decision: 'pending',
  bid_decision_reason: '',
});

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SolicitationsPage />
    </QueryClientProvider>,
  );
}

const page = <T,>(items: T[]) => ({ items, total: items.length, offset: 0, limit: 200 });

beforeEach(() => {
  vi.spyOn(solicitationsApi, 'offers').mockResolvedValue(
    page([
      { id: 'o1', proponent_name: 'Acme', currency: 'KWD', amount: '1200.500', published_rank: 1, status: 'submitted' },
      { id: 'o2', proponent_name: 'Silent', currency: 'KWD', amount: null, published_rank: null, status: 'submitted' },
    ]),
  );
  vi.spyOn(solicitationsApi, 'results').mockResolvedValue({
    offer_count: 2,
    unknown_amount_count: 1,
    lowest_submitted: [{ offer_id: 'o1', proponent_name: 'Acme', amount: '1200.500', currency: 'KWD' }],
    awards: [{ lot_code: 'L1', awardee_name: 'Acme', amount: null, currency: 'KWD' }],
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('SolicitationsPage', () => {
  it('shows unknown amounts as unknown, never as zero, and the award by lot', async () => {
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([row('KWD')]));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
    const tab = await screen.findByTestId('offers-tab');
    await waitFor(() => expect(tab.textContent).toContain('Silent'));
    expect(tab.textContent).toContain('Unknown');
    expect(screen.getByTestId('offers-awards').textContent).toContain('L1: Acme');
    expect(screen.getByTestId('offers-lowest').textContent).toContain('Acme');
  });

  it('creates a solicitation in the chosen currency', async () => {
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([]));
    const create = vi.spyOn(solicitationsApi, 'create').mockResolvedValue(row('JPY'));
    renderPage();
    const form = await screen.findByTestId('solicitation-form');
    const inputs = form.querySelectorAll('input');
    fireEvent.change(inputs[0]!, { target: { value: 'Bridge' } });
    fireEvent.change(inputs[2]!, { target: { value: 'jpy' } });
    fireEvent.click(screen.getByRole('button', { name: 'New solicitation' }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0]).toMatchObject({ title: 'Bridge', currency: 'JPY' });
  });

  it('keeps no-bid disabled until a reason is given, and estimating needs approval', async () => {
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([row('USD')]));
    const decide = vi.spyOn(solicitationsApi, 'bidDecision').mockResolvedValue(row('USD'));
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(page([]));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
    const noBid = (await screen.findByRole('button', { name: 'No bid' })) as HTMLButtonElement;
    expect(noBid.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'margin' } });
    expect(noBid.disabled).toBe(false);
    fireEvent.click(noBid);
    await waitFor(() => expect(decide).toHaveBeenCalledWith('s1', 'no_bid', 'margin'));
    fireEvent.click(screen.getByRole('button', { name: 'Estimate' }));
    expect((await screen.findByRole('button', { name: 'New revision' }) as HTMLButtonElement).disabled).toBe(true);
  });
});
