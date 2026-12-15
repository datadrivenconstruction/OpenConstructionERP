// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The procurement plan raises one package per open trade; the price mirror
// shows lowest, median, outliers and a missing price as a dash, never a zero.

import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, cleanup, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, second?: unknown) => {
      if (typeof second === 'string') return second;
      if (second && typeof second === 'object' && 'defaultValue' in second) {
        const opts = second as { defaultValue?: string } & Record<string, unknown>;
        let dv = String(opts.defaultValue ?? '');
        for (const [k, v] of Object.entries(opts)) {
          if (k !== 'defaultValue') dv = dv.replaceAll(`{{${k}}}`, String(v));
        }
        return dv;
      }
      return key;
    },
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => undefined },
  I18nextProvider: ({ children }: { children: unknown }) => children,
  Trans: ({ children }: { children?: unknown }) => children ?? null,
}));

const api = vi.hoisted(() => ({
  getProcurementPlan: vi.fn(),
  getProcurementPlanValidation: vi.fn(),
  splitBoqIntoPackages: vi.fn(),
  getPriceMirror: vi.fn(),
}));
vi.mock('../api', () => api);

import { ProcurementPlanPanel } from '../ProcurementPlanPanel';
import { PriceMirrorTable } from '../PriceMirrorTable';

const wrap = (ui: React.ReactNode) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
};

const section = (id: string, ordinal: string, state: string, packages: string[] = []) => ({
  section_id: id,
  ordinal,
  description: `Trade ${ordinal}`,
  line_count: 2,
  covered_line_count: state === 'unpackaged' ? 0 : 2,
  budget: '1000.00',
  state,
  package_ids: packages,
});

afterEach(cleanup);
beforeEach(() => vi.clearAllMocks());

describe('ProcurementPlanPanel', () => {
  const plan = (sections: ReturnType<typeof section>[], open: number) => ({
    sections,
    packages: [{ package_id: 'p1', name: 'Earthworks', status: 'issued', line_count: 2, budget: '1000.00', awarded_total: null, delta: null, delta_pct: null }],
    overlaps: [],
    totals: { budget: '2000.00', unpackaged_budget: '1000.00', awarded_total: '0.00', awarded_budget: '0.00', awarded_delta: '0.00', section_count: sections.length, unpackaged_section_count: open },
  });

  it('splits the bill and refreshes the package list', async () => {
    api.getProcurementPlan.mockResolvedValue(plan([section('s1', '01', 'out_to_tender', ['p1']), section('s2', '02', 'unpackaged')], 1));
    api.getProcurementPlanValidation.mockResolvedValue({ passed: false, results: [{ rule_id: 'r', severity: 'warning', passed: false, message: 'Section 02 is in no tender package', element_ref: 's2', suggestion: null }] });
    api.splitBoqIntoPackages.mockResolvedValue([{ id: 'p2', name: 'Concrete' }]);
    const onSplit = vi.fn();
    wrap(<ProcurementPlanPanel projectId="pr" boqs={[{ id: 'b1', name: 'Bill' }]} currency="EUR" onOpenPackage={vi.fn()} onSplit={onSplit} />);

    expect(await screen.findByText('Trade 02')).toBeTruthy();
    expect(screen.getByTestId('plan-issues').textContent).toContain('Section 02');
    fireEvent.click(screen.getByRole('button', { name: 'Split into packages' }));
    await waitFor(() => expect(api.splitBoqIntoPackages).toHaveBeenCalledWith('pr', 'b1'));
    await waitFor(() => expect(onSplit).toHaveBeenCalled());
  });

  it('has nothing to split when every trade is packaged, and opens a package from its row', async () => {
    api.getProcurementPlan.mockResolvedValue(plan([section('s1', '01', 'out_to_tender', ['p1'])], 0));
    api.getProcurementPlanValidation.mockResolvedValue({ passed: true, results: [] });
    const onOpen = vi.fn();
    wrap(<ProcurementPlanPanel projectId="pr" boqs={[{ id: 'b1', name: 'Bill' }]} currency="EUR" onOpenPackage={onOpen} onSplit={vi.fn()} />);

    const split = (await screen.findByRole('button', { name: 'Split into packages' })) as HTMLButtonElement;
    expect(split.disabled).toBe(true);
    fireEvent.click(await screen.findByRole('button', { name: 'Earthworks' }));
    expect(onOpen).toHaveBeenCalledWith('p1');
  });
});

describe('PriceMirrorTable', () => {
  it('marks the outlier, shows lowest and median, and a missing price as a dash', async () => {
    const cell = (bid_id: string, rate: string | null, flag: 'high' | 'low' | null = null, lowest = false) => ({
      bid_id, priced: rate !== null, rate, total: rate, flag, lowest,
    });
    const bidder = (bid_id: string, name: string, missing = 0) => ({
      bid_id, company_name: name, currency: 'EUR', comparable: true, total: '1', lines: 1, priced: 1, missing, high: 0, low: 0,
    });
    api.getPriceMirror.mockResolvedValue({
      package_id: 'p1', currency: 'EUR', outlier_threshold_pct: 15,
      bidders: [bidder('a', 'Firm A'), bidder('b', 'Firm B'), bidder('c', 'Firm C', 1)],
      rows: [{
        position_id: 'l1', ordinal: '01.0010', description: 'Excavate', unit: 'm3', quantity: 10, budget_rate: '9',
        min_rate: '10', median_rate: '10.5', missing: 1,
        bids: [cell('a', '10', null, true), cell('b', '10.5'), cell('c', null)],
      }, {
        position_id: 'l2', ordinal: '01.0020', description: 'Backfill', unit: 'm3', quantity: 10, budget_rate: '9',
        min_rate: '5', median_rate: '5.1', missing: 0,
        bids: [cell('a', '5', null, true), cell('b', '5.1'), cell('c', '9', 'high')],
      }],
      totals: { line_count: 2, missing_prices: 1, outliers: 1 },
      validation: [{ rule_id: 'tendering_price_mirror.bid_fully_priced', severity: 'warning', passed: false, message: 'Firm C left 1 line(s) unpriced', element_ref: 'c', suggestion: null }],
    });
    wrap(<PriceMirrorTable packageId="p1" currency="EUR" />);

    expect(await screen.findByText('Excavate')).toBeTruthy();
    const rows = screen.getAllByRole('row');
    const first = rows.find((r) => r.textContent?.includes('Excavate'))!;
    expect(first.textContent).toContain('\u2013');
    expect(first.textContent).not.toMatch(/(^|[^\d.,])0[.,]00/);
    const second = rows.find((r) => r.textContent?.includes('Backfill'))!;
    expect(second.querySelector('[data-flag="high"]')).toBeTruthy();
    expect(screen.getByTestId('mirror-issues').textContent).toContain('Firm C');
    expect(screen.getByText(/1 missing prices, 1 prices 15%/)).toBeTruthy();
  });

  it('says so when there is nothing to compare', async () => {
    api.getPriceMirror.mockResolvedValue({ package_id: 'p1', currency: '', outlier_threshold_pct: 15, bidders: [], rows: [], totals: { line_count: 0, missing_prices: 0, outliers: 0 } });
    wrap(<PriceMirrorTable packageId="p1" currency="EUR" />);
    expect(await screen.findByText('No bids to compare yet')).toBeTruthy();
  });
});
