import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { defaultValue?: string } & Record<string, unknown>) => {
      if (typeof opts === 'object' && opts && 'defaultValue' in opts) {
        let dv = opts.defaultValue ?? '';
        for (const [k, v] of Object.entries(opts)) {
          if (k !== 'defaultValue') dv = dv.replaceAll(`{{${k}}}`, String(v));
        }
        return dv;
      }
      return key;
    },
    i18n: { language: 'en', changeLanguage: vi.fn() },
  }),
  Trans: ({ children }: { children: React.ReactNode }) => children,
  initReactI18next: { type: '3rdParty', init: () => {} },
  I18nextProvider: ({ children }: { children: React.ReactNode }) => children,
}));

const mocks = vi.hoisted(() => ({ addToast: vi.fn(), status: vi.fn(), generate: vi.fn() }));
vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (selector: (s: { addToast: typeof mocks.addToast }) => unknown) =>
    selector({ addToast: mocks.addToast }),
}));
vi.mock('./api', () => ({
  costModelApi: { getBudgetSyncStatus: mocks.status, generateBudgetFromBoq: mocks.generate },
}));

import { BudgetSyncCard } from './BudgetSyncCard';

afterEach(() => {
  cleanup();
  mocks.addToast.mockReset();
  mocks.status.mockReset();
  mocks.generate.mockReset();
});

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <BudgetSyncCard projectId="p1" boqs={[{ id: 'b1', name: 'Bid' }]} selectedBoqId="" onSelectBoq={() => {}} />
    </QueryClientProvider>,
  );
}

describe('<BudgetSyncCard>', () => {
  it('hints how many positions have no budget line', async () => {
    mocks.status.mockResolvedValue({ boq_id: 'b1', positions: 5, wired: 3, unwired: 2 });
    renderCard();
    expect(await screen.findByText('Positions without a budget line: 2.')).toBeTruthy();
  });

  it('reports how many lines the sync added', async () => {
    mocks.status.mockResolvedValue({ boq_id: 'b1', positions: 5, wired: 3, unwired: 2 });
    mocks.generate.mockResolvedValue([{ id: 'l1' }, { id: 'l2' }]);
    renderCard();
    fireEvent.click(await screen.findByRole('button', { name: /Sync new positions/i }));
    await waitFor(() => expect(mocks.addToast).toHaveBeenCalledTimes(1));
    const toast = mocks.addToast.mock.calls[0]![0] as { type: string; title: string };
    expect(toast.type).toBe('success');
    expect(toast.title).toBe('Budget lines added: 2. Existing lines were not changed.');
    expect(mocks.generate).toHaveBeenCalledWith('p1', 'b1');
  });

  it('says which positions of a revision are budgeted already', async () => {
    mocks.status.mockResolvedValue({
      boq_id: 'b1', positions: 6, wired: 0, unwired: 2, carried: 4, carried_changed: 1, unmatched: 0,
      budgeted_revision: 'Main bill',
    });
    renderCard();
    expect(await screen.findByText('Positions without a budget line: 2.')).toBeTruthy();
    expect(screen.getByText(/Already budgeted in "Main bill" and not added again: 4\./)).toBeTruthy();
    expect(screen.getByText(/With a different total here: 1\./)).toBeTruthy();
  });

  it('refuses to sync a revision that cannot be matched, and says why', async () => {
    mocks.status.mockResolvedValue({
      boq_id: 'b1', positions: 4, wired: 0, unwired: 1, carried: 2, carried_changed: 0, unmatched: 1,
      budgeted_revision: 'Main bill',
    });
    renderCard();
    expect((await screen.findAllByText(/Positions here without a clear match: 1\./)).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: /Sync new positions/i }));
    expect(mocks.generate).not.toHaveBeenCalled();
  });

  it('says so when nothing was new', async () => {
    mocks.status.mockResolvedValue({ boq_id: 'b1', positions: 2, wired: 2, unwired: 0 });
    mocks.generate.mockResolvedValue([]);
    renderCard();
    fireEvent.click(await screen.findByRole('button', { name: /Sync new positions/i }));
    await waitFor(() => expect(mocks.addToast).toHaveBeenCalledTimes(1));
    expect((mocks.addToast.mock.calls[0]![0] as { type: string }).type).toBe('info');
  });
});
