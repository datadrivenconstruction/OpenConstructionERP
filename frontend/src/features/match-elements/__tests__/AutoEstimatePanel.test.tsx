// Auto-estimate summary: money in the reader's number locale, error and empty results.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => {} },
  useTranslation: () => ({
    t: (k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? k,
    i18n: { language: 'de' },
  }),
}));

vi.mock('../api', () => ({
  matchElementsApi: {
    autoEstimate: vi.fn(),
    autoEstimateProgress: vi.fn().mockResolvedValue({ status: 'idle', stage: 'idle', done: 0, total: 0, error: null }),
  },
}));

import { matchElementsApi } from '../api';
import { AutoEstimatePanel } from '../AutoEstimatePanel';
import { usePreferencesStore } from '@/stores/usePreferencesStore';

const run = matchElementsApi.autoEstimate as ReturnType<typeof vi.fn>;
const base = {
  boq_id: 'b1', groups_total: 4, groups_matched: 3, groups_confirmed: 2, groups_applied: 2,
  groups_needing_review: 2, positions_created: 2, coverage_pct: 62.5, currency: 'EUR',
  grand_total: '1234567.891', resource_totals: { labor: 1000.5, material: 0 }, skipped: [], error: null,
};

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><AutoEstimatePanel sessionId="s1" threshold={0.8} /></MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  cleanup();
  run.mockReset();
  usePreferencesStore.setState({ numberLocale: 'de-DE' } as never);
});

describe('AutoEstimatePanel', () => {
  it('passes the threshold and shows the summary in the number locale', async () => {
    run.mockResolvedValue(base);
    mount();
    fireEvent.click(screen.getByRole('button', { name: /Build estimate automatically/ }));
    await screen.findByText('62.5%');
    expect(run).toHaveBeenCalledWith('s1', { threshold: 0.8 });
    expect(screen.getByText('2 / 4')).toBeTruthy();
    expect(screen.getByText('1.234.567,89 EUR')).toBeTruthy();
    expect(screen.getByText(/Labour|labor/).textContent).toContain('1.000,50 EUR');
    expect(screen.getByRole('link').getAttribute('href')).toBe('/boq/b1');
  });

  it('shows the catalogue hint and no summary when the run reports an error', async () => {
    run.mockResolvedValue({ ...base, boq_id: null, positions_created: 0, error: 'no_catalogue_rows:none' });
    mount();
    fireEvent.click(screen.getByRole('button', { name: /Build estimate automatically/ }));
    await screen.findByText(/no searchable rows/);
    expect(screen.queryByText('Coverage')).toBeNull();
  });

  it('renders an empty session (zero groups, no resources, no BOQ) without a link', async () => {
    run.mockResolvedValue({ ...base, boq_id: null, groups_total: 0, groups_needing_review: 0, positions_created: 0,
      coverage_pct: 0, currency: null, grand_total: 0, resource_totals: {} });
    mount();
    fireEvent.click(screen.getByRole('button', { name: /Build estimate automatically/ }));
    await screen.findByText('0%');
    expect(screen.getByText('0 / 0')).toBeTruthy();
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByRole('list')).toBeNull();
  });

  it('toasts on failure', async () => {
    run.mockRejectedValue(new Error('boom'));
    mount();
    fireEvent.click(screen.getByRole('button', { name: /Build estimate automatically/ }));
    await waitFor(() => expect(run).toHaveBeenCalled());
    expect(screen.queryByText('Coverage')).toBeNull();
  });
});
