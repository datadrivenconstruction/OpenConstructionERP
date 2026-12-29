// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Every estimate screen says when its total leaves money out, and never invents a difference. */
import type { ReactElement } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const api = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/shared/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/shared/lib/api')>()),
  apiGet: (url: string) => api.get(url),
}));

import { BOQCompareDrawer } from './BOQCompareDrawer';
import { CostBreakdownPanel } from './CostBreakdownPanel';
import { CostRiskPanel } from './CostRiskPanel';
import { SensitivityChart } from './SensitivityChart';
import { VersionHistoryDrawer } from './VersionHistoryDrawer';
import { BranchCompareDrawer } from './branches/BranchCompareDrawer';
import { BranchControls } from './branches/BranchControls';
import type { BranchNode } from './branches/branchApi';
import { ProjectAnalyticsGrid } from '../project-intelligence/components/ProjectAnalyticsGrid';

const COMPLETE = { is_total_complete: true, fx_missing: [], blended_currencies: [], unresolved_markups: [], unreadable_lines: [] };
const MISSING = { ...COMPLETE, is_total_complete: false, fx_missing: [{ currency: 'USD', amount: '500.00', position_count: 1 }] };
const MESSAGE = 'Not in the total, no exchange rate: 500.00 USD';

/** Answers a request by the first key its URL contains. */
function serve(routes: Record<string, unknown>) {
  api.get.mockImplementation((url: string) => {
    const key = Object.keys(routes).find((k) => url.includes(k));
    return key ? Promise.resolve(routes[key]) : Promise.resolve([]);
  });
}

function show(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.get.mockReset();
});

describe('panels of one estimate', () => {
  const panels = [
    {
      name: 'cost breakdown',
      ui: <CostBreakdownPanel boqId="b1" projectId="p1" locale="en-US" />,
      open: null,
      route: 'cost-breakdown',
      data: {
        boq_id: 'b1',
        grand_total: '100.00',
        direct_cost: '100.00',
        categories: [{ type: 'material', amount: '100.00', percentage: 100, item_count: 1 }],
        markups: [],
        top_resources: [],
      },
    },
    {
      name: 'sensitivity',
      ui: <SensitivityChart boqId="b1" projectId="p1" locale="en-US" />,
      open: /Sensitivity/,
      route: 'sensitivity',
      data: {
        currency: 'EUR',
        base_total: '100.00',
        variation_pct: 10,
        items: [{ ordinal: '1', description: 'Wall', total: '100.00', share_pct: 100, impact_low: '-10.00', impact_high: '10.00' }],
      },
    },
    {
      name: 'cost risk',
      ui: <CostRiskPanel boqId="b1" projectId="p1" locale="en-US" />,
      open: /Risk/,
      route: 'cost-risk',
      data: {
        currency: 'EUR',
        iterations: 1000,
        base_total: '100.00',
        percentiles: { p10: '90', p25: '95', p50: '100', p75: '105', p80: '106', p90: '110' },
        contingency_p80: '6.00',
        contingency_pct: 6,
        recommended_budget: '106.00',
        histogram: [],
        risk_drivers: [],
      },
    },
  ];

  it.each(panels)('$name names money without an exchange rate', async ({ ui, open, route, data }) => {
    serve({ [route]: { ...data, ...MISSING } });
    show(ui);
    if (open) fireEvent.click((await screen.findAllByRole('button', { name: open }))[0]!);
    expect(await screen.findByTestId('incomplete-total')).toHaveTextContent(MESSAGE);
    expect(screen.getByRole('link', { name: 'Set exchange rate' })).toHaveAttribute('href', '/projects/p1/settings#fx-rates');
  });

  it.each(panels)('$name shows no notice on a complete total', async ({ ui, open, route, data }) => {
    serve({ [route]: { ...data, ...COMPLETE } });
    show(ui);
    if (open) fireEvent.click((await screen.findAllByRole('button', { name: open }))[0]!);
    await waitFor(() => expect(document.body.textContent).toMatch(/100/));
    expect(screen.queryByTestId('incomplete-total')).toBeNull();
  });

  it('keeps the breakdown on screen when all of its money is left out', async () => {
    serve({ 'cost-breakdown': { ...panels[0]!.data, direct_cost: '0', grand_total: '0', categories: [], ...MISSING } });
    show(panels[0]!.ui);
    expect(await screen.findByTestId('incomplete-total')).toHaveTextContent(MESSAGE);
  });
});

describe('version history', () => {
  const snap = (id: string, extra: Record<string, unknown>) => ({
    id,
    boq_id: 'b1',
    name: id,
    position_count: 3,
    grand_total: '1000.00',
    grand_total_basis: 'grand_total',
    currency: 'EUR',
    is_total_complete: true,
    fx_missing: [],
    created_at: '2026-12-01T10:00:00Z',
    created_by: null,
    ...extra,
  });
  const open = (newer: Record<string, unknown>, older: Record<string, unknown>) => {
    serve({ snapshots: [snap('Newer', newer), snap('Older', older)] });
    show(<VersionHistoryDrawer boqId="b1" projectId="p1" isOpen onClose={() => {}} />);
    return screen.findByText('Newer');
  };

  it('shows the difference of two totals that measure the same', async () => {
    await open({ grand_total: '1250.00' }, {});
    expect(document.body.textContent).toMatch(/\+250/);
    expect(screen.queryByText('Not comparable')).toBeNull();
    expect(screen.queryByTestId('incomplete-total')).toBeNull();
  });

  it('shows no difference between a grand total and a plain sum of lines', async () => {
    await open({ grand_total: '1250.00' }, { grand_total_basis: 'positions_only' });
    expect(screen.getByText('Not comparable')).toBeInTheDocument();
    expect(screen.getByText('Sum of lines, without markups')).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\+250/);
  });

  it('shows no difference between two currencies', async () => {
    await open({ grand_total: '1250.00', currency: 'USD' }, {});
    expect(screen.getByText('Not comparable')).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\+250/);
  });

  it('names what a snapshot total leaves out', async () => {
    await open({ is_total_complete: false, fx_missing: MISSING.fx_missing }, {});
    expect(screen.getByTestId('incomplete-total')).toHaveTextContent(MESSAGE);
  });
});

describe('branches', () => {
  const node = (id: string, extra: Partial<BranchNode>): BranchNode => ({
    boq_id: id,
    name: id,
    is_main: false,
    parent_boq_id: 'main',
    status: 'open',
    note: '',
    is_locked: false,
    created_at: '2026-12-01T10:00:00Z',
    created_by: null,
    author: '',
    position_count: 1,
    direct_cost: null,
    grand_total: null,
    delta_vs_parent: null,
    base_snapshot_id: null,
    source_snapshot_id: null,
    merged_at: null,
    merged_by: null,
    merge_snapshot_id: null,
    design_option: null,
    ...extra,
  });
  const names = [node('main', { is_main: true, parent_boq_id: null }), node('variant', {})];
  const tree = (nodes: BranchNode[]) => ({ main_boq_id: 'main', currency: 'EUR', can_merge: false, nodes, design_options: [] });

  it('asks for totals only once the panel is open and never shows a missing one as zero', async () => {
    let price: (value: unknown) => void = () => {};
    api.get.mockImplementation((url: string) =>
      url.includes('with_totals=false') ? Promise.resolve(tree(names)) : new Promise((resolve) => (price = resolve)),
    );
    show(<BranchControls boqId="main" boqName="Main" projectId="p1" branchOfId={null} onNavigate={vi.fn()} onChanged={vi.fn()} />);
    await waitFor(() => expect(screen.getByTestId('branch-switcher')).toHaveTextContent('1'));
    expect(api.get.mock.calls.map(([url]) => url)).toEqual(['/v1/boq/boqs/main/branches/?with_totals=false']);

    fireEvent.click(screen.getByTestId('branch-switcher'));
    const list = await screen.findByTestId('branch-tree');
    expect(list.textContent).not.toMatch(/0[.,]00/);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/v1/boq/boqs/main/branches/'));

    price(tree([{ ...names[0]!, grand_total: '1000.00' }, { ...names[1]!, grand_total: '900.00', ...MISSING }]));
    await waitFor(() => expect(list).toHaveTextContent(/900/));
    expect(within(list).getAllByTestId('incomplete-total')).toHaveLength(1);
  });

  const comparison = (extra: Record<string, unknown>, delta: string | null) => ({
    a_boq_id: 'main',
    b_boq_id: 'variant',
    a_name: 'main',
    b_name: 'variant',
    currency: 'EUR',
    summary: { added: 0, removed: 0, changed: 1, unchanged: 0, total_a: '1000.00', total_b: '900.00', delta, delta_percent: null },
    rows: [
      {
        key: '1', change_type: 'changed', changed_fields: ['unit_rate'], ordinal: '1', description: 'Wall', unit: 'm3',
        a_description: null, b_description: null, a_quantity: '1', b_quantity: '1', a_unit_rate: '1000', b_unit_rate: '900',
        a_total: '1000.00', b_total: '900.00', delta, section_key: '', section: '', cost_group: '',
      },
    ],
    by_section: [],
    by_cost_group: [],
    ...extra,
  });
  const drawer = <BranchCompareDrawer nodes={names} currentBoqId="variant" projectId="p1" isOpen onClose={() => {}} />;

  it('compares two branches of one currency with a difference', async () => {
    serve({ compare: comparison({ comparable: true }, '-100.00') });
    show(drawer);
    expect((await screen.findAllByText(/-100/)).length).toBeGreaterThan(0);
    expect(screen.queryByText('Not comparable')).toBeNull();
  });

  it('gives branches of two currencies no difference and each its own currency', async () => {
    serve({ compare: comparison({ comparable: false, other_currency: 'USD', b_currency: 'USD', b_fx_missing: MISSING.fx_missing }, null) });
    show(drawer);
    expect((await screen.findAllByText('Not comparable')).length).toBe(2);
    expect(document.body.textContent).toMatch(/1.?000(\.00)? EUR/);
    expect(document.body.textContent).toMatch(/900(\.00)? USD/);
    expect(screen.getByTestId('incomplete-total')).toHaveTextContent(MESSAGE);
  });
});

describe('estimate comparison', () => {
  const compared = (summary: Record<string, unknown>, delta: string | null) => ({
    base_boq_id: 'b1',
    other_boq_id: 'b2',
    base_boq_name: 'One',
    other_boq_name: 'Two',
    summary: {
      base_currency: 'EUR', added: 0, removed: 0, qty_changed: 0, rate_changed: 1, changed: 1, unchanged: 0,
      old_direct_cost_base: '1000.00', new_direct_cost_base: '900.00', direct_cost_delta_base: delta, ...summary,
    },
    rows: [
      {
        change_type: 'changed', match_key: '1', reference_code: null, ordinal: '1', description: 'Wall', unit: 'm3',
        old_quantity: '1', new_quantity: '1', old_unit_rate: '1000', new_unit_rate: '900', old_total: '1000', new_total: '900',
        old_total_base: '1000', new_total_base: '900', currency: 'EUR', total_delta_base: delta,
      },
    ],
  });
  const drawer = <BOQCompareDrawer boqId="b1" projectId="p1" initialOtherId="b2" isOpen onClose={() => {}} />;

  it('shows the difference when both bills share a currency', async () => {
    serve({ compare: compared({ comparable: true, other_currency: 'EUR' }, '-100.00') });
    show(drawer);
    expect((await screen.findAllByText(/-100/)).length).toBeGreaterThan(0);
    expect(screen.queryByText('Not comparable')).toBeNull();
  });

  it('reads "Not comparable" instead of zero, with the other bill in its own currency', async () => {
    serve({ compare: compared({ comparable: false, other_currency: 'USD', old_fx_missing: MISSING.fx_missing }, null) });
    show(drawer);
    expect((await screen.findAllByText('Not comparable')).length).toBe(2);
    expect(screen.getByText('USD')).toBeInTheDocument();
    expect(screen.getByTestId('incomplete-total')).toHaveTextContent(MESSAGE);
  });
});

describe('project intelligence cost drivers', () => {
  const row = { position_id: 'x', description: 'Wall', total_cost: '100.00', currency: 'CHF', unit_rate_currency: 'CHF', share_of_total: 1 };

  it.each([[true, 0], [false, 1]] as const)('with complete shares %s shows %i notices', async (complete, notices) => {
    api.get.mockImplementation((url: string) =>
      url.includes('line-items')
        ? Promise.resolve([{ ...row, is_share_complete: complete, fx_missing: complete ? [] : MISSING.fx_missing }])
        : Promise.reject(new Error('not served')),
    );
    show(<ProjectAnalyticsGrid projectId="p1" />);
    const card = await screen.findByTestId('pi-widget-cost-drivers');
    await waitFor(() => expect(card).toHaveTextContent('(CHF)'));
    expect(within(card).queryAllByTestId('incomplete-total')).toHaveLength(notices);
  });
});
